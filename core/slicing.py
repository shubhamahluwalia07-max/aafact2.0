"""
AAFACT 2.0 - Corticotomy & Defect Slicing Engine
Module 2: Dynamic Plane Ordering, Kerf Compensation, Watertight Capping & STL Export.
"""
import os
import re
import zipfile
import numpy as np
import trimesh
import manifold3d  # noqa: F401 - required backend engine for trimesh.boolean(..., engine="manifold")
from core.parser import parse_bone_filename


def _sanitize_token(value: str, fallback: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9]+', '_', (value or '').strip()).strip('_')
    return cleaned or fallback


def _extract_bone_metadata(
    aligned_stl_path: str,
    patient_name: str | None,
    laterality: str | None,
    anatomy: str | None,
) -> tuple[str, str, str]:
    base = os.path.basename(aligned_stl_path)
    match = re.match(
        r'^Aligned_(.+?)_(Left|Right)_([A-Za-z]+)_TTL[\d.]+mm\.stl$',
        base,
        re.IGNORECASE,
    )
    if match:
        parsed_patient = match.group(1)
        parsed_lat = match.group(2).capitalize()
        parsed_anat = match.group(3).capitalize()
    else:
        parsed = parse_bone_filename(base)
        parsed_patient = parsed['patient_name']
        parsed_lat = parsed['laterality']
        parsed_anat = parsed['anatomy']

    return (
        _sanitize_token(patient_name or parsed_patient, "Patient"),
        _sanitize_token(laterality or parsed_lat, "Right"),
        _sanitize_token(anatomy or parsed_anat, "Tibia"),
    )


def prepare_input_mesh(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """
    Cleans, deduplicates, and orients the input aligned mesh prior to boolean slicing.
    Never calls deprecated remove_duplicate_faces().
    """
    cleaned = mesh.copy()
    cleaned.merge_vertices()
    cleaned.update_faces(cleaned.nondegenerate_faces())
    cleaned.update_faces(cleaned.unique_faces())
    cleaned.remove_unreferenced_vertices()
    trimesh.repair.fix_winding(cleaned)
    trimesh.repair.fix_inversion(cleaned)

    if not cleaned.is_watertight:
        trimesh.repair.fill_holes(cleaned)
        trimesh.repair.fix_normals(cleaned)

    return cleaned


def _slice_halfspace_fallback(
    mesh: trimesh.Trimesh,
    plane_normal: list[float],
    plane_origin: list[float],
) -> trimesh.Trimesh | None:
    """
    Safe planar slice fallback using trimesh.intersections.slice_mesh_plane(cap=True)
    with explicit cap winding verification and re-welding.
    """
    sliced = trimesh.intersections.slice_mesh_plane(
        mesh,
        plane_normal=plane_normal,
        plane_origin=plane_origin,
        cap=True,
    )
    if not isinstance(sliced, trimesh.Trimesh) or len(sliced.faces) == 0:
        return None

    sliced.merge_vertices()
    sliced.update_faces(sliced.nondegenerate_faces())
    sliced.update_faces(sliced.unique_faces())
    trimesh.repair.fix_winding(sliced)
    trimesh.repair.fix_inversion(sliced)

    # In slice_mesh_plane, plane_normal points into the kept half-space,
    # so the outward normal of the newly created cut cap is -plane_normal.
    outward_normal = -np.asarray(plane_normal, dtype=float)
    norm_len = float(np.linalg.norm(outward_normal))
    if norm_len > 0.0:
        outward_normal /= norm_len
        origin_arr = np.asarray(plane_origin, dtype=float)
        vert_dists = np.abs((sliced.vertices - origin_arr) @ outward_normal)
        cap_mask = np.all(vert_dists[sliced.faces] < 1e-4, axis=1)
        if np.any(cap_mask):
            dots = sliced.face_normals[cap_mask] @ outward_normal
            inverted_cap_indices = np.flatnonzero(cap_mask)[dots < 0.0]
            if len(inverted_cap_indices) > 0:
                faces = sliced.faces.copy()
                faces[inverted_cap_indices] = faces[inverted_cap_indices][:, ::-1]
                sliced = trimesh.Trimesh(vertices=sliced.vertices, faces=faces, process=False)
                sliced.merge_vertices()
                sliced.remove_unreferenced_vertices()
                trimesh.repair.fix_winding(sliced)
                trimesh.repair.fix_inversion(sliced)

    return sliced


def slice_interval_manifold(
    mesh: trimesh.Trimesh,
    z_min_cut: float,
    z_max_cut: float,
    cut_bottom: bool = True,
    cut_top: bool = True,
) -> trimesh.Trimesh:
    """
    Extracts a watertight segment spanning [z_min_cut, z_max_cut] using exact
    Manifold3D boolean intersection against a watertight bounding slab box, with
    planar capping fallback if the input mesh is non-manifold.
    """
    if z_max_cut <= z_min_cut:
        raise ValueError(f"Invalid Z slice interval: [{z_min_cut}, {z_max_cut}]")

    bounds = mesh.bounds
    span = bounds[1] - bounds[0]
    xy_margin = max(float(np.max(span[:2])), 100.0)
    x_size = float(span[0]) + 2.0 * xy_margin
    y_size = float(span[1]) + 2.0 * xy_margin
    z_size = float(z_max_cut - z_min_cut)

    center = np.array(
        [
            0.5 * (float(bounds[0][0]) + float(bounds[1][0])),
            0.5 * (float(bounds[0][1]) + float(bounds[1][1])),
            0.5 * (float(z_min_cut) + float(z_max_cut)),
        ],
        dtype=float,
    )
    slab_box = trimesh.creation.box(extents=[x_size, y_size, z_size])
    slab_box.apply_translation(center)

    try:
        segment = trimesh.boolean.intersection(
            [mesh, slab_box],
            engine="manifold",
            check_volume=False,
        )
        if isinstance(segment, trimesh.Trimesh) and len(segment.faces) > 0 and segment.is_watertight:
            return segment
    except Exception as e:
        print(f"[Manifold3D Boolean Warning] intersection failed, using planar fallback: {e}")

    # Safe fallback for non-manifold input meshes
    seg = mesh.copy()
    if cut_top:
        sliced = _slice_halfspace_fallback(
            seg,
            plane_normal=[0.0, 0.0, -1.0],
            plane_origin=[0.0, 0.0, float(z_max_cut)],
        )
        if sliced is not None:
            seg = sliced
    if cut_bottom:
        sliced = _slice_halfspace_fallback(
            seg,
            plane_normal=[0.0, 0.0, 1.0],
            plane_origin=[0.0, 0.0, float(z_min_cut)],
        )
        if sliced is not None:
            seg = sliced

    return seg


def finalize_segment_mesh(seg: trimesh.Trimesh) -> trimesh.Trimesh:
    """
    Runs post-cut vertex welding, orphan vertex removal, and outward normal repair.
    """
    seg.merge_vertices()
    seg.remove_unreferenced_vertices()
    trimesh.repair.fix_normals(seg)
    return seg


def compute_segment_metrics(mesh: trimesh.Trimesh, ttl_mm: float) -> dict:
    """
    Calculates physical and geometric properties of an isolated segment.
    """
    if mesh is None or len(mesh.faces) == 0:
        return {
            'length_mm': 0.0,
            'length_pct': 0.0,
            'z_max': 0.0,
            'z_min': 0.0,
            'volume_cm3': 0.0,
            'is_watertight': False,
            'vertex_count': 0,
            'face_count': 0
        }
    z_max = float(np.max(mesh.vertices[:, 2]))
    z_min = float(np.min(mesh.vertices[:, 2]))
    length_mm = max(0.0, z_max - z_min)
    length_pct = (length_mm / ttl_mm) * 100.0 if ttl_mm > 0 else 0.0

    vol = 0.0
    try:
        if mesh.is_watertight:
            vol = float(mesh.volume / 1000.0)
        else:
            vol = float(abs(mesh.convex_hull.volume) / 1000.0) * 0.65
    except Exception:
        vol = 0.0

    return {
        'length_mm': round(length_mm, 2),
        'length_pct': round(length_pct, 1),
        'z_max': round(z_max, 2),
        'z_min': round(z_min, 2),
        'volume_cm3': round(max(0.0, vol), 2),
        'is_watertight': bool(mesh.is_watertight),
        'vertex_count': len(mesh.vertices),
        'face_count': len(mesh.faces)
    }


def execute_corticotomy_slicing(
    aligned_stl_path: str,
    output_dir: str,
    ttl_mm: float,
    defect_start_pct: float,
    defect_length_pct: float,
    corticotomy_pct: float,
    saw_kerf_mm: float = 0.0,
    clearance_value: float = 0.5,
    clearance_unit: str = "pct",
    patient_name: str | None = None,
    laterality: str | None = None,
    anatomy: str | None = None,
) -> dict:
    """
    Module 2 Corticotomy & Defect Slicing Engine.

    Coordinates:
    - Proximal Tibial Plateau: Z = 0.0 mm (0% TTL)
    - Distal Joint Line: Z = -TTL mm (100% TTL)

    Dynamic Plane Ordering Logic:
    - If Corticotomy < Defect Start:
      * Proximal: 0% to Corticotomy
      * Transport: Corticotomy to Defect Start
      * Void (Defect - Deleted): Defect Start to Defect End
      * Distal: Defect End to 100%
    - If Corticotomy > Defect End:
      * Proximal: 0% to Defect Start
      * Void (Defect - Deleted): Defect Start to Defect End
      * Transport: Defect End to Corticotomy
      * Distal: Corticotomy to 100%

    Exports:
    - proximal_[filename].stl
    - transport_[filename].stl
    - distal_[filename].stl
    - ZIP archive containing all 3 segments
    """
    os.makedirs(output_dir, exist_ok=True)

    # Load and pre-clean aligned mesh
    # CRITICAL: Rely on trimesh.load(..., force='mesh', process=True) and NEVER call remove_duplicate_faces()
    raw_mesh = trimesh.load(aligned_stl_path, force='mesh', process=True)
    mesh = prepare_input_mesh(raw_mesh)

    safe_patient, safe_laterality, safe_anatomy = _extract_bone_metadata(
        aligned_stl_path, patient_name, laterality, anatomy
    )

    # Convert percentages to Z coordinates
    # Distance from proximal joint line d = (pct / 100) * TTL
    # Z coordinate = -d
    defect_end_pct = defect_start_pct + defect_length_pct

    # Boundary checks and sanitization
    defect_start_pct = max(1.0, min(95.0, float(defect_start_pct)))
    defect_end_pct = max(defect_start_pct + 1.0, min(99.0, float(defect_end_pct)))
    defect_length_pct = defect_end_pct - defect_start_pct
    corticotomy_pct = max(1.0, min(99.0, float(corticotomy_pct)))

    # Disallow corticotomy inside defect zone
    if defect_start_pct <= corticotomy_pct <= defect_end_pct:
        if corticotomy_pct - defect_start_pct < defect_end_pct - corticotomy_pct:
            corticotomy_pct = max(1.0, defect_start_pct - 5.0)
        else:
            corticotomy_pct = min(99.0, defect_end_pct + 5.0)

    # Physical Z coordinates (all <= 0.0)
    z_defect_start = - (defect_start_pct / 100.0) * ttl_mm
    z_defect_end = - (defect_end_pct / 100.0) * ttl_mm
    z_corticotomy = - (corticotomy_pct / 100.0) * ttl_mm

    # Kerf offset and Phase 3 clearance
    half_kerf = max(0.0, float(saw_kerf_mm)) / 2.0
    clearance_val = max(0.0, float(clearance_value))
    unit = (clearance_unit or "pct").strip().lower()
    if unit not in ("pct", "mm"):
        unit = "pct"

    z_mesh_min = float(mesh.bounds[0][2])
    z_mesh_max = float(mesh.bounds[1][2])
    z_pad = max(10.0, 0.05 * float(ttl_mm))

    if corticotomy_pct < defect_start_pct:
        # Proximal Corticotomy configuration
        ordering_mode = "Proximal Corticotomy (Corticotomy < Defect Start)"
        proximal_mesh = slice_interval_manifold(
            mesh,
            z_min_cut=z_corticotomy + half_kerf,
            z_max_cut=z_mesh_max + z_pad,
            cut_bottom=True,
            cut_top=False,
        )
        transport_mesh = slice_interval_manifold(
            mesh,
            z_min_cut=z_defect_start + half_kerf,
            z_max_cut=z_corticotomy - half_kerf,
            cut_bottom=True,
            cut_top=True,
        )
        distal_mesh = slice_interval_manifold(
            mesh,
            z_min_cut=z_mesh_min - z_pad,
            z_max_cut=z_defect_end - half_kerf,
            cut_bottom=False,
            cut_top=True,
        )
    else:
        # Distal Corticotomy configuration
        ordering_mode = "Distal Corticotomy (Corticotomy > Defect End)"
        proximal_mesh = slice_interval_manifold(
            mesh,
            z_min_cut=z_defect_start + half_kerf,
            z_max_cut=z_mesh_max + z_pad,
            cut_bottom=True,
            cut_top=False,
        )
        transport_mesh = slice_interval_manifold(
            mesh,
            z_min_cut=z_corticotomy + half_kerf,
            z_max_cut=z_defect_end - half_kerf,
            cut_bottom=True,
            cut_top=True,
        )
        distal_mesh = slice_interval_manifold(
            mesh,
            z_min_cut=z_mesh_min - z_pad,
            z_max_cut=z_corticotomy - half_kerf,
            cut_bottom=False,
            cut_top=True,
        )

    proximal_mesh = finalize_segment_mesh(proximal_mesh)
    transport_mesh = finalize_segment_mesh(transport_mesh)
    distal_mesh = finalize_segment_mesh(distal_mesh)

    # Compute axial Z-gap between facing cut surfaces of proximal and transport
    prox_z_min = float(proximal_mesh.bounds[0][2])
    prox_z_max = float(proximal_mesh.bounds[1][2])
    trans_z_min = float(transport_mesh.bounds[0][2])
    trans_z_max = float(transport_mesh.bounds[1][2])

    if prox_z_min >= trans_z_max:
        gap_mm = prox_z_min - trans_z_max
        sign = 1.0
    else:
        gap_mm = trans_z_min - prox_z_max
        sign = -1.0
    gap_mm = max(0.0, float(gap_mm))

    clearance_mm = (clearance_val / 100.0) * gap_mm if unit == "pct" else clearance_val

    dz_1 = 0.0
    dz_2 = sign * (0.50 * gap_mm)
    dz_3 = sign * max(0.0, gap_mm - clearance_mm)
    phase3_pct = (abs(dz_3) / gap_mm) * 100.0 if gap_mm > 0.0 else 0.0

    # Sanitized descriptive clinical metadata prefix
    meta = (
        f"{safe_patient}_{safe_laterality}_{safe_anatomy}"
        f"_TTL{ttl_mm:.1f}mm"
        f"_Def{defect_start_pct:.1f}-{defect_end_pct:.1f}pct"
        f"_Cort{corticotomy_pct:.1f}pct"
    )

    prox_filename = f"Proximal_{meta}.stl"
    dist_filename = f"Distal_{meta}.stl"
    prox_path = os.path.join(output_dir, prox_filename)
    dist_path = os.path.join(output_dir, dist_filename)

    proximal_mesh.export(prox_path)
    distal_mesh.export(dist_path)

    p1_stl_filename = f"Transport_{meta}_Phase1_0pct_0.0mm.stl"
    p2_stl_filename = f"Transport_{meta}_Phase2_50pct_{abs(dz_2):.1f}mm.stl"
    p3_stl_filename = f"Transport_{meta}_Phase3_{phase3_pct:.1f}pct_{abs(dz_3):.1f}mm.stl"

    p1_zip_filename = f"{meta}_Phase1_0pct_0.0mm.zip"
    p2_zip_filename = f"{meta}_Phase2_50pct_{abs(dz_2):.1f}mm.zip"
    p3_zip_filename = f"{meta}_Phase3_{phase3_pct:.1f}pct_{abs(dz_3):.1f}mm.zip"

    phase_specs = [
        ("phase_1", "Phase 1 (0%)", 0.0, dz_1, p1_stl_filename, p1_zip_filename),
        ("phase_2", "Phase 2 (50%)", 50.0, dz_2, p2_stl_filename, p2_zip_filename),
        ("phase_3", f"Phase 3 ({phase3_pct:.1f}%)", round(phase3_pct, 2), dz_3, p3_stl_filename, p3_zip_filename),
    ]

    phases_out = {}
    for key, label, pct, dz, stl_fn, zip_fn in phase_specs:
        stl_path = os.path.join(output_dir, stl_fn)
        zip_path = os.path.join(output_dir, zip_fn)

        stage_mesh = transport_mesh.copy()
        if dz != 0.0:
            stage_mesh.apply_translation([0.0, 0.0, float(dz)])
        stage_mesh.export(stl_path)

        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            zipf.write(prox_path, arcname=prox_filename)
            zipf.write(stl_path, arcname=stl_fn)
            zipf.write(dist_path, arcname=dist_filename)

        phases_out[key] = {
            'label': label,
            'pct': pct,
            'dz_mm': round(dz, 4),
            'abs_dz_mm': round(abs(dz), 4),
            'stl_filename': stl_fn,
            'download_url': f"/api/download/cut_segments/{stl_fn}",
            'zip_filename': zip_fn,
            'zip_download_url': f"/api/download/cut_segments/{zip_fn}",
        }

    # Metrics
    prox_metrics = compute_segment_metrics(proximal_mesh, ttl_mm)
    trans_metrics = compute_segment_metrics(transport_mesh, ttl_mm)
    dist_metrics = compute_segment_metrics(distal_mesh, ttl_mm)

    defect_length_mm = round(abs(z_defect_end - z_defect_start), 2)
    defect_volume_cm3 = round(
        max(0.0, (mesh.volume / 1000.0) - (prox_metrics['volume_cm3'] + trans_metrics['volume_cm3'] + dist_metrics['volume_cm3'])),
        2
    ) if mesh.is_watertight else round(defect_length_mm * 1.5, 2)

    return {
        'status': 'success',
        'ordering_mode': ordering_mode,
        'ttl_mm': round(ttl_mm, 2),
        'saw_kerf_mm': round(saw_kerf_mm, 2),
        'planes': {
            'defect_start': {
                'pct': round(defect_start_pct, 1),
                'mm': round(abs(z_defect_start), 2),
                'z_coord': round(z_defect_start, 2)
            },
            'defect_end': {
                'pct': round(defect_end_pct, 1),
                'mm': round(abs(z_defect_end), 2),
                'z_coord': round(z_defect_end, 2)
            },
            'corticotomy': {
                'pct': round(corticotomy_pct, 1),
                'mm': round(abs(z_corticotomy), 2),
                'z_coord': round(z_corticotomy, 2)
            }
        },
        'defect': {
            'length_pct': round(defect_length_pct, 1),
            'length_mm': defect_length_mm,
            'volume_cm3': defect_volume_cm3
        },
        'segments': {
            'proximal': {
                'filename': prox_filename,
                'download_url': f"/api/download/cut_segments/{prox_filename}",
                'metrics': prox_metrics
            },
            'transport': {
                'filename': p1_stl_filename,
                'download_url': f"/api/download/cut_segments/{p1_stl_filename}",
                'metrics': trans_metrics
            },
            'distal': {
                'filename': dist_filename,
                'download_url': f"/api/download/cut_segments/{dist_filename}",
                'metrics': dist_metrics
            }
        },
        'transport_phases': {
            'meta': meta,
            'gap_mm': round(gap_mm, 4),
            'clearance_value': round(clearance_val, 4),
            'clearance_unit': unit,
            'clearance_mm': round(clearance_mm, 4),
            'phase3_pct': round(phase3_pct, 2),
            'phases': phases_out,
        }
    }
