import io
import os
import tempfile
import zipfile
import numpy as np
import trimesh
import app


def _build_temp_tibia_stl(filepath: str, length_mm: float = 375.0) -> None:
    """Builds a temporary watertight tapered tibia mesh for test verification only."""
    n_slices = 48
    n_pts = 32
    theta = np.linspace(0, 2 * np.pi, n_pts, endpoint=False)
    z_vals = np.linspace(0, -length_mm, n_slices)
    verts = []
    for z in z_vals:
        t = -z / length_mm
        if t < 0.2:
            rx = 30.0 - 14.0 * (t / 0.2)
            ry = 22.0 - 8.0 * (t / 0.2)
        elif t > 0.85:
            dt = (t - 0.85) / 0.15
            rx = 16.0 + 6.0 * dt
            ry = 14.0 + 4.0 * dt
        else:
            rx, ry = 16.0, 14.0
        verts.append(np.column_stack([rx * np.cos(theta), ry * np.sin(theta), np.full(n_pts, z)]))
    all_verts = np.vstack(verts)

    faces = []
    for s in range(n_slices - 1):
        for p in range(n_pts):
            pn = (p + 1) % n_pts
            i0, i1 = s * n_pts + p, s * n_pts + pn
            i2, i3 = (s + 1) * n_pts + pn, (s + 1) * n_pts + p
            faces.append([i0, i1, i2])
            faces.append([i0, i2, i3])

    from shapely.geometry import Polygon
    poly_top = Polygon(all_verts[:n_pts, :2])
    v_top_2d, f_top_2d = trimesh.creation.triangulate_polygon(poly_top, engine="earcut")
    top_offset = len(all_verts)
    all_verts = np.vstack([all_verts, np.column_stack([v_top_2d, np.zeros(len(v_top_2d))])])
    for tri in f_top_2d:
        faces.append([top_offset + int(tri[0]), top_offset + int(tri[1]), top_offset + int(tri[2])])

    bot_s = (n_slices - 1) * n_pts
    poly_bot = Polygon(all_verts[bot_s:bot_s + n_pts, :2])
    v_bot_2d, f_bot_2d = trimesh.creation.triangulate_polygon(poly_bot, engine="earcut")
    bot_offset = len(all_verts)
    all_verts = np.vstack([all_verts, np.column_stack([v_bot_2d, np.full(len(v_bot_2d), -length_mm)])])
    for tri in f_bot_2d:
        faces.append([bot_offset + int(tri[0]), bot_offset + int(tri[2]), bot_offset + int(tri[1])])

    mesh = trimesh.Trimesh(vertices=all_verts, faces=faces, process=True)
    mesh.fix_normals()
    mesh.export(filepath)


def test_full_workflow():
    client = app.app.test_client()

    # Verify sample endpoints are removed
    assert client.get('/api/samples').status_code == 404
    assert client.post('/api/samples/load', json={'filename': 'test.stl'}).status_code == 404

    # Verify root HTML starts empty without sample cases or transport HUD slider
    r_home = client.get('/')
    assert r_home.status_code == 200
    html = r_home.get_data(as_text=True)
    assert 'Bone Transport Simulation' not in html
    assert 'Quick Load Clinical Test Cases' not in html
    assert 'Ashok' not in html and 'Balvir' not in html

    with tempfile.TemporaryDirectory() as tmpdir:
        stl_path = os.path.join(tmpdir, 'Case01_Right_Tibia.stl')
        _build_temp_tibia_stl(stl_path, length_mm=375.0)

        with open(stl_path, 'rb') as fh:
            r1 = client.post(
                '/api/upload',
                data={'file': (fh, 'Case01_Right_Tibia.stl')},
                content_type='multipart/form-data',
            )
        assert r1.status_code == 200, f"Upload failed: {r1.data}"
        uploaded = r1.json['uploaded'][0]

        r2 = client.post('/api/align', json={
            'filename': uploaded['filename'],
            'patient_name': uploaded['patient_name'],
            'laterality': uploaded['laterality'],
            'anatomy': uploaded['anatomy'],
        })
        assert r2.status_code == 200, f"Align failed: {r2.data}"
        j2 = r2.json['data']
        expected_aligned_name = "Case01_Right_Aligned.stl"
        assert j2['aligned_filename'] == expected_aligned_name, j2['aligned_filename']
        assert j2['proximal_z_origin'] == 0.0

        # Test default 0.5% clearance (99.5% transport)
        r3 = client.post('/api/slice', json={
            'aligned_filename': j2['aligned_filename'],
            'ttl_mm': j2['ttl_mm'],
            'defect_start_pct': 20.0,
            'defect_length_pct': 25.0,
            'corticotomy_pct': 75.0,
            'saw_kerf_mm': 0.5,
            'clearance_value': 0.5,
            'clearance_unit': 'pct',
            'patient_name': uploaded['patient_name'],
            'laterality': uploaded['laterality'],
            'anatomy': uploaded['anatomy'],
        })
        assert r3.status_code == 200, f"Slice failed: {r3.data}"
        j3 = r3.json['data']
        tp = j3['transport_phases']
        meta = tp['meta']
        gap_mm = tp['gap_mm']
        assert abs(tp['phase3_pct'] - 99.5) < 0.05, tp['phase3_pct']

        prox_fn_p1 = f"{meta}_Phase1_Proximal.stl"
        prox_m = trimesh.load(os.path.join(app.CUT_DIR, prox_fn_p1), force='mesh', process=True)

        for pkey, phasename, expected_dist in [
            ('phase_1', 'Phase1', gap_mm),
            ('phase_2', 'Phase2', 0.5 * gap_mm),
            ('phase_3', 'Phase3', 0.005 * gap_mm),
        ]:
            pinfo = tp['phases'][pkey]
            assert pinfo['zip_filename'] == f"{meta}_{phasename}.zip", pinfo['zip_filename']
            assert pinfo['stl_filename'] == f"{meta}_{phasename}_Transport.stl", pinfo['stl_filename']
            zr = client.get(pinfo['zip_download_url'])
            assert zr.status_code == 200 and len(zr.data) > 0
            expected_members = {
                f"{meta}_{phasename}_Proximal.stl",
                f"{meta}_{phasename}_Transport.stl",
                f"{meta}_{phasename}_Distal.stl",
            }
            with zipfile.ZipFile(io.BytesIO(zr.data)) as zf:
                names = set(zf.namelist())
                assert names == expected_members, names
                for member in names:
                    m = trimesh.load(io.BytesIO(zf.read(member)), file_type='stl', force='mesh', process=True)
                    assert m.is_watertight is True, f"{pkey}/{member} not watertight"
                    assert m.is_winding_consistent is True, f"{pkey}/{member} inconsistent winding"
                    assert m.volume > 0, f"{pkey}/{member} volume <= 0"
                    _, edge_counts = np.unique(m.edges_sorted, axis=0, return_counts=True)
                    assert np.all(edge_counts == 2), f"{pkey}/{member} has non-manifold edges"

            t_m = trimesh.load(os.path.join(app.CUT_DIR, pinfo['stl_filename']), force='mesh', process=True)
            actual_dist = float(prox_m.bounds[0][2] - t_m.bounds[1][2])
            assert abs(actual_dist - expected_dist) < 0.01, f"{pkey}: {actual_dist} != {expected_dist}"

        # Test mm clearance (5.0 mm)
        r4 = client.post('/api/slice', json={
            'aligned_filename': j2['aligned_filename'],
            'ttl_mm': j2['ttl_mm'],
            'defect_start_pct': 20.0,
            'defect_length_pct': 25.0,
            'corticotomy_pct': 75.0,
            'saw_kerf_mm': 0.5,
            'clearance_value': 5.0,
            'clearance_unit': 'mm',
            'patient_name': uploaded['patient_name'],
            'laterality': uploaded['laterality'],
            'anatomy': uploaded['anatomy'],
        })
        assert r4.status_code == 200
        p3_mm = r4.json['data']['transport_phases']['phases']['phase_3']
        t_m3 = trimesh.load(os.path.join(app.CUT_DIR, p3_mm['stl_filename']), force='mesh', process=True)
        actual_dist_mm = float(prox_m.bounds[0][2] - t_m3.bounds[1][2])
        assert abs(actual_dist_mm - 5.0) < 0.01, f"mm clearance: {actual_dist_mm} != 5.0"

    print("[ALL TESTS PASSED SUCCESSFULLY!]")


if __name__ == '__main__':
    test_full_workflow()
