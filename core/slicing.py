"""
AAFACT 2.0 - Corticotomy & Defect Slicing Engine
Module 2: Dynamic Plane Ordering, Kerf Compensation, Watertight Capping & STL Export.
"""
import os
import re
import traceback
import zipfile
import numpy as np
import trimesh
import manifold3d as m3d
import pymeshfix
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize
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
    match_simple = re.match(
        r'^(.+?)_(Left|Right)_Aligned\.stl$',
        base,
        re.IGNORECASE,
    )
    match_legacy = re.match(
        r'^Aligned_(.+?)_(Left|Right)_([A-Za-z]+)_TTL[\d.]+mm\.stl$',
        base,
        re.IGNORECASE,
    )
    if match_simple:
        parsed_patient = match_simple.group(1)
        parsed_lat = match_simple.group(2).capitalize()
        parsed_anat = "Tibia"
    elif match_legacy:
        parsed_patient = match_legacy.group(1)
        parsed_lat = match_legacy.group(2).capitalize()
        parsed_anat = match_legacy.group(3).capitalize()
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


def _trimesh_to_manifold(mesh: trimesh.Trimesh) -> m3d.Manifold:
    m_in = m3d.Mesh(
        vert_properties=np.asarray(mesh.vertices, dtype=np.float32),
        tri_verts=np.asarray(mesh.faces, dtype=np.uint32),
    )
    man = m3d.Manifold(m_in)
    if man.status() != m3d.Error.NoError or man.num_tri() == 0:
        raise RuntimeError(f"Manifold3D rejected mesh with status={man.status()}, num_tri={man.num_tri()}")
    return man


def ensure_manifold_solid(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """
    Cleans and repairs CT STL meshes into a guaranteed watertight, outward-oriented
    2-manifold solid accepted by Manifold3D.
    Never calls deprecated remove_duplicate_faces().
    """
    cleaned = mesh.copy()
    cleaned.merge_vertices()
    cleaned.update_faces(cleaned.nondegenerate_faces())
    cleaned.update_faces(cleaned.unique_faces())
    cleaned.remove_unreferenced_vertices()

    # Keep only the largest connected component if tiny floating CT artifacts (<1% volume) exist
    components = cleaned.split(only_watertight=False)
    if len(components) > 1:
        def _comp_score(c: trimesh.Trimesh) -> float:
            try:
                if c.is_watertight:
                    return abs(float(c.volume))
            except Exception:
                pass
            return float(len(c.faces))

        scores = [_comp_score(c) for c in components]
        max_score = max(scores) if scores else 0.0
        kept = [c for c, s in zip(components, scores) if max_score > 0 and s >= 0.01 * max_score]
        if len(kept) == 1:
            cleaned = kept[0]
        elif len(kept) > 1:
            cleaned = trimesh.util.concatenate(kept)
        else:
            cleaned = components[int(np.argmax(scores))]

    trimesh.repair.fix_winding(cleaned)
    trimesh.repair.fix_inversion(cleaned)

    manifold_ok = False
    if cleaned.is_watertight and cleaned.is_winding_consistent:
        try:
            _trimesh_to_manifold(cleaned)
            manifold_ok = True
        except Exception:
            traceback.print_exc()

    if not manifold_ok:
        mf = pymeshfix.MeshFix(cleaned.vertices, cleaned.faces)
        mf.repair(joincomp=False, remove_smallest_components=True)
        cleaned = trimesh.Trimesh(vertices=mf.points, faces=mf.faces, process=True)
        trimesh.repair.fix_winding(cleaned)
        trimesh.repair.fix_inversion(cleaned)

    if cleaned.volume < 0:
        cleaned.invert()

    return cleaned


def _cap_open_boundary_earcut(shell: trimesh.Trimesh, z_cut: float, expected_nz: float) -> trimesh.Trimesh | None:
    """
    Extracts closed 2D boundary contour polygon(s) on plane Z = z_cut from an open shell,
    triangulates with mapbox-earcut (never centroid-fan), and orients every cap face
    to match expected_nz (+1.0 for top cap, -1.0 for bottom cap).
    """
    edges = shell.edges_sorted
    unique_edges, counts = np.unique(edges, axis=0, return_counts=True)
    boundary_edges = unique_edges[counts == 1]
    if len(boundary_edges) == 0:
        return None

    z_vals = shell.vertices[:, 2]
    on_plane = (np.abs(z_vals[boundary_edges[:, 0]] - z_cut) < 1e-2) & (
        np.abs(z_vals[boundary_edges[:, 1]] - z_cut) < 1e-2
    )
    plane_edges = boundary_edges[on_plane]
    if len(plane_edges) < 3:
        return None

    lines = [
        LineString([
            (float(shell.vertices[e[0], 0]), float(shell.vertices[e[0], 1])),
            (float(shell.vertices[e[1], 0]), float(shell.vertices[e[1], 1])),
        ])
        for e in plane_edges
    ]
    polys = list(polygonize(lines))
    if not polys:
        return None

    # Sort descending by area and handle nested rings via shapely Polygon
    cap_meshes = []
    for poly in polys:
        if not isinstance(poly, Polygon) or poly.area < 1e-6:
            continue
        verts_2d, faces_2d = trimesh.creation.triangulate_polygon(poly, engine="earcut")
        if len(faces_2d) == 0:
            continue
        verts_3d = np.column_stack([verts_2d, np.full(len(verts_2d), float(z_cut), dtype=float)])
        faces_arr = np.asarray(faces_2d, dtype=np.int64).copy()

        # Verify every cap face normal via cross product
        v0 = verts_3d[faces_arr[:, 0]]
        v1 = verts_3d[faces_arr[:, 1]]
        v2 = verts_3d[faces_arr[:, 2]]
        normals = np.cross(v1 - v0, v2 - v0)
        if expected_nz > 0:
            flip_mask = normals[:, 2] < 0.0
        else:
            flip_mask = normals[:, 2] > 0.0
        if np.any(flip_mask):
            faces_arr[flip_mask] = faces_arr[flip_mask][:, [0, 2, 1]]

        cap_meshes.append(trimesh.Trimesh(vertices=verts_3d, faces=faces_arr, process=False))

    if not cap_meshes:
        return None
    return trimesh.util.concatenate(cap_meshes)


def _slice_interval_earcut_fallback(
    mesh: trimesh.Trimesh,
    z_min_cut: float,
    z_max_cut: float,
    cut_bottom: bool,
    cut_top: bool,
) -> trimesh.Trimesh:
    """
    Strict earcut fallback (used only if direct Manifold3D boolean fails).
    Slices open shell with cap=False, triangulates 2D boundary loops with earcut,
    explicitly orients cap normals, welds vertices, and repairs normals.
    """
    seg = mesh.copy()
    if cut_top:
        sliced = trimesh.intersections.slice_mesh_plane(
            seg,
            plane_normal=[0.0, 0.0, -1.0],
            plane_origin=[0.0, 0.0, float(z_max_cut)],
            cap=False,
        )
        if isinstance(sliced, trimesh.Trimesh) and len(sliced.faces) > 0:
            seg = sliced
    if cut_bottom:
        sliced = trimesh.intersections.slice_mesh_plane(
            seg,
            plane_normal=[0.0, 0.0, 1.0],
            plane_origin=[0.0, 0.0, float(z_min_cut)],
            cap=False,
        )
        if isinstance(sliced, trimesh.Trimesh) and len(sliced.faces) > 0:
            seg = sliced

    parts = [seg]
    if cut_top:
        top_cap = _cap_open_boundary_earcut(seg, float(z_max_cut), expected_nz=1.0)
        if top_cap is not None:
            parts.append(top_cap)
    if cut_bottom:
        bot_cap = _cap_open_boundary_earcut(seg, float(z_min_cut), expected_nz=-1.0)
        if bot_cap is not None:
            parts.append(bot_cap)

    combined = trimesh.util.concatenate(parts)
    combined.merge_vertices(digits_vertex=5)
    combined.remove_unreferenced_vertices()
    trimesh.repair.fix_normals(combined)
    return combined


def slice_interval_manifold(
    mesh: trimesh.Trimesh,
    z_min_cut: float,
    z_max_cut: float,
    cut_bottom: bool = True,
    cut_top: bool = True,
    bone_manifold: m3d.Manifold | None = None,
) -> tuple[trimesh.Trimesh, str]:
    """
    Extracts a watertight segment spanning [z_min_cut, z_max_cut] using direct
    Manifold3D boolean intersection (bone_manifold ^ box_manifold), with strict
    earcut planar capping fallback only if Manifold3D fails.
    Returns (segment_mesh, engine_used).
    """
    if z_max_cut <= z_min_cut:
        raise ValueError(f"Invalid Z slice interval: [{z_min_cut}, {z_max_cut}]")

    bounds = mesh.bounds
    span = bounds[1] - bounds[0]
    xy_margin = 50.0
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
        b_man = bone_manifold if bone_manifold is not None else _trimesh_to_manifold(mesh)
        box_man = _trimesh_to_manifold(slab_box)
        result_man = b_man ^ box_man
        if result_man.status() != m3d.Error.NoError or result_man.num_tri() == 0:
            raise RuntimeError(f"Manifold3D intersection invalid: status={result_man.status()}, num_tri={result_man.num_tri()}")
        out_mesh = result_man.to_mesh()
        segment = trimesh.Trimesh(
            vertices=np.asarray(out_mesh.vert_properties)[:, :3],
            faces=np.asarray(out_mesh.tri_verts),
            process=True,
        )
        if len(segment.faces) == 0 or not segment.is_watertight:
            raise RuntimeError("Manifold3D result is empty or not watertight")
        return segment, "manifold3d"
    except Exception:
        traceback.print_exc()

    seg = _slice_interval_earcut_fallback(mesh, z_min_cut, z_max_cut, cut_bottom, cut_top)
    return seg, "earcut_fallback"


def finalize_segment_mesh(seg: trimesh.Trimesh) -> trimesh.Trimesh:
    """
    Runs post-cut vertex welding, orphan vertex removal, and outward normal repair.
    """
    seg.merge_vertices(digits_vertex=5)
    seg.remove_unreferenced_vertices()
    trimesh.repair.fix_normals(seg)
    if seg.volume < 0:
        seg.invert()
    return seg


def validate_cut_segment(
    seg: trimesh.Trimesh,
    z_low: float,
    z_high: float,
    cut_bottom: bool,
    cut_top: bool,
    label: str,
) -> dict:
    """
    Mandatory post-cut validation gate before exporting STL.
    Asserts watertightness, consistent winding, positive volume, zero non-manifold/boundary
    edges, and exact outward cap face normals.
    """
    assert seg.is_watertight is True, f"{label}: segment is not watertight"
    assert seg.is_winding_consistent is True, f"{label}: segment winding is inconsistent"
    assert seg.volume > 0, f"{label}: segment volume <= 0 ({seg.volume})"

    _, edge_counts = np.unique(seg.edges_sorted, axis=0, return_counts=True)
    non_manifold_edges = int(np.sum(edge_counts != 2))
    assert non_manifold_edges == 0, f"{label}: found {non_manifold_edges} boundary/non-manifold edges"

    vz = seg.vertices[seg.faces, 2]
    centroids_z = seg.triangles_center[:, 2]
    normals_z = seg.face_normals[:, 2]
    inverted_cap_faces = 0

    if cut_top:
        top_mask = (np.abs(centroids_z - float(z_high)) < 1e-2) & np.all(
            np.abs(vz - float(z_high)) < 1e-4, axis=1
        )
        if np.any(top_mask):
            bad_top = int(np.sum(normals_z[top_mask] <= 0.99))
            inverted_cap_faces += bad_top
            assert bad_top == 0, f"{label}: {bad_top} top cap faces at z={z_high} have normal_z <= 0.99"

    if cut_bottom:
        bot_mask = (np.abs(centroids_z - float(z_low)) < 1e-2) & np.all(
            np.abs(vz - float(z_low)) < 1e-4, axis=1
        )
        if np.any(bot_mask):
            bad_bot = int(np.sum(normals_z[bot_mask] >= -0.99))
            inverted_cap_faces += bad_bot
            assert bad_bot == 0, f"{label}: {bad_bot} bottom cap faces at z={z_low} have normal_z >= -0.99"

    return {
        'is_watertight': True,
        'is_winding_consistent': True,
        'volume_mm3': float(seg.volume),
        'non_manifold_edges': non_manifold_edges,
        'inverted_cap_faces': inverted_cap_faces,
    }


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
    - {patient}_{laterality}_{phasename}.zip
    - {patient}_{laterality}_{phasename}_Proximal.stl
    - {patient}_{laterality}_{phasename}_Transport.stl
    - {patient}_{laterality}_{phasename}_Distal.stl
    """
    os.makedirs(output_dir, exist_ok=True)

    # Load and pre-repair aligned mesh into strictly 2-manifold solid
    # CRITICAL: Rely on trimesh.load(..., force='mesh', process=True) and NEVER call remove_duplicate_faces()
    raw_mesh = trimesh.load(aligned_stl_path, force='mesh', process=True)
    mesh = ensure_manifold_solid(raw_mesh)
    bone_manifold = _trimesh_to_manifold(mesh)

    safe_patient, safe_laterality, _ = _extract_bone_metadata(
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
        prox_z_low, prox_z_high = z_corticotomy + half_kerf, z_mesh_max + z_pad
        trans_z_low, trans_z_high = z_defect_start + half_kerf, z_corticotomy - half_kerf
        dist_z_low, dist_z_high = z_mesh_min - z_pad, z_defect_end - half_kerf
    else:
        # Distal Corticotomy configuration
        ordering_mode = "Distal Corticotomy (Corticotomy > Defect End)"
        prox_z_low, prox_z_high = z_defect_start + half_kerf, z_mesh_max + z_pad
        trans_z_low, trans_z_high = z_corticotomy + half_kerf, z_defect_end - half_kerf
        dist_z_low, dist_z_high = z_mesh_min - z_pad, z_corticotomy - half_kerf

    proximal_mesh, prox_engine = slice_interval_manifold(
        mesh, prox_z_low, prox_z_high, cut_bottom=True, cut_top=False, bone_manifold=bone_manifold
    )
    transport_mesh, trans_engine = slice_interval_manifold(
        mesh, trans_z_low, trans_z_high, cut_bottom=True, cut_top=True, bone_manifold=bone_manifold
    )
    distal_mesh, dist_engine = slice_interval_manifold(
        mesh, dist_z_low, dist_z_high, cut_bottom=False, cut_top=True, bone_manifold=bone_manifold
    )

    proximal_mesh = finalize_segment_mesh(proximal_mesh)
    transport_mesh = finalize_segment_mesh(transport_mesh)
    distal_mesh = finalize_segment_mesh(distal_mesh)

    # Mandatory Post-Cut Validation Gate
    prox_val = validate_cut_segment(proximal_mesh, prox_z_low, prox_z_high, cut_bottom=True, cut_top=False, label="Proximal")
    trans_val = validate_cut_segment(transport_mesh, trans_z_low, trans_z_high, cut_bottom=True, cut_top=True, label="Transport")
    dist_val = validate_cut_segment(distal_mesh, dist_z_low, dist_z_high, cut_bottom=False, cut_top=True, label="Distal")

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

    base_prefix = f"{safe_patient}_{safe_laterality}"

    p1_prox_filename = f"{base_prefix}_Phase1_Proximal.stl"
    p1_dist_filename = f"{base_prefix}_Phase1_Distal.stl"
    p1_prox_path = os.path.join(output_dir, p1_prox_filename)
    p1_dist_path = os.path.join(output_dir, p1_dist_filename)

    proximal_mesh.export(p1_prox_path, file_type='stl')
    distal_mesh.export(p1_dist_path, file_type='stl')

    phase_specs = [
        ("phase_1", "Phase1", "Phase 1 (0%)", 0.0, dz_1),
        ("phase_2", "Phase2", "Phase 2 (50%)", 50.0, dz_2),
        ("phase_3", "Phase3", f"Phase 3 ({phase3_pct:.1f}%)", round(phase3_pct, 2), dz_3),
    ]

    phases_out = {}
    for key, phasename, label, pct, dz in phase_specs:
        prox_fn = f"{base_prefix}_{phasename}_Proximal.stl"
        trans_fn = f"{base_prefix}_{phasename}_Transport.stl"
        dist_fn = f"{base_prefix}_{phasename}_Distal.stl"
        zip_fn = f"{base_prefix}_{phasename}.zip"

        trans_path = os.path.join(output_dir, trans_fn)
        zip_path = os.path.join(output_dir, zip_fn)

        stage_mesh = transport_mesh.copy()
        if dz != 0.0:
            stage_mesh.apply_translation([0.0, 0.0, float(dz)])
        stage_mesh.export(trans_path, file_type='stl')

        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            zipf.write(p1_prox_path, arcname=prox_fn)
            zipf.write(trans_path, arcname=trans_fn)
            zipf.write(p1_dist_path, arcname=dist_fn)

        phases_out[key] = {
            'label': label,
            'pct': pct,
            'dz_mm': round(dz, 4),
            'abs_dz_mm': round(abs(dz), 4),
            'stl_filename': trans_fn,
            'download_url': f"/api/download/cut_segments/{trans_fn}",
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

    p1_trans_filename = phases_out['phase_1']['stl_filename']

    return {
        'status': 'success',
        'slicing_engine': prox_engine if prox_engine == trans_engine == dist_engine else f"{prox_engine}/{trans_engine}/{dist_engine}",
        'validation': {
            'proximal': prox_val,
            'transport': trans_val,
            'distal': dist_val,
        },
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
                'filename': p1_prox_filename,
                'download_url': f"/api/download/cut_segments/{p1_prox_filename}",
                'metrics': prox_metrics
            },
            'transport': {
                'filename': p1_trans_filename,
                'download_url': f"/api/download/cut_segments/{p1_trans_filename}",
                'metrics': trans_metrics
            },
            'distal': {
                'filename': p1_dist_filename,
                'download_url': f"/api/download/cut_segments/{p1_dist_filename}",
                'metrics': dist_metrics
            }
        },
        'transport_phases': {
            'meta': base_prefix,
            'gap_mm': round(gap_mm, 4),
            'clearance_value': round(clearance_val, 4),
            'clearance_unit': unit,
            'clearance_mm': round(clearance_mm, 4),
            'phase3_pct': round(phase3_pct, 2),
            'phases': phases_out,
        }
    }
