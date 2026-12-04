/**
 * AAFACT 2.0 - Frontend Application Controller
 */

document.addEventListener('DOMContentLoaded', () => {
  const viewer = new BoneViewer3D('three-canvas');

  const state = {
    currentFile: null,
    patientName: '',
    laterality: 'Right',
    anatomy: 'Tibia',
    rawGeometry: null,
    alignedGeometry: null,

    alignedFilename: null,
    alignedMeshUrl: null,
    ttlMm: 375.0,

    defectStartPct: 20.0,
    defectLengthPct: 25.0,
    corticotomyPct: 75.0,
    sawKerfMm: 0.0,
    clearanceValue: 0.5,
    clearanceUnit: 'pct',
    activeTransportPhase: 'phase_1',

    sliceData: null
  };

  const els = {
    tabBtn1: document.getElementById('tab-btn-1'),
    tabBtn2: document.getElementById('tab-btn-2'),
    tabBtn3: document.getElementById('tab-btn-3'),
    tabContent1: document.getElementById('tab-content-1'),
    tabContent2: document.getElementById('tab-content-2'),
    tabContent3: document.getElementById('tab-content-3'),

    activeBoneChip: document.getElementById('active-bone-chip'),
    activeBoneBadge: document.getElementById('active-bone-badge'),

    dropzone: document.getElementById('dropzone'),
    fileInput: document.getElementById('file-input'),
    metaCard: document.getElementById('metadata-card'),
    inputPatientName: document.getElementById('input-patient-name'),
    selectAnatomy: document.getElementById('select-anatomy'),
    latOptionRight: document.getElementById('lat-option-right'),
    latOptionLeft: document.getElementById('lat-option-left'),
    btnRunAlignment: document.getElementById('btn-run-alignment'),
    alignmentCard: document.getElementById('alignment-card'),
    readoutTtl: document.getElementById('readout-ttl'),
    readoutZPlateau: document.getElementById('readout-z-plateau'),
    readoutZDistal: document.getElementById('readout-z-distal'),
    readoutVolume: document.getElementById('readout-volume'),
    btnDownloadAligned: document.getElementById('btn-download-aligned'),
    btnProceedModule2: document.getElementById('btn-proceed-module2'),

    presetABtn: document.getElementById('preset-a-btn'),
    presetBBtn: document.getElementById('preset-b-btn'),
    ttlInputModule2: document.getElementById('input-ttl-module2'),

    sliderDefectStart: document.getElementById('slider-defect-start'),
    inputDefectStartPct: document.getElementById('input-defect-start-pct'),
    inputDefectStartMm: document.getElementById('input-defect-start-mm'),

    sliderDefectLength: document.getElementById('slider-defect-length'),
    inputDefectLengthPct: document.getElementById('input-defect-length-pct'),
    inputDefectLengthMm: document.getElementById('input-defect-length-mm'),

    readoutDefectEndPct: document.getElementById('readout-defect-end-pct'),
    readoutDefectEndMm: document.getElementById('readout-defect-end-mm'),

    sliderCorticotomy: document.getElementById('slider-corticotomy'),
    inputCorticotomyPct: document.getElementById('input-corticotomy-pct'),
    inputCorticotomyMm: document.getElementById('input-corticotomy-mm'),

    inputSawKerfMm: document.getElementById('input-saw-kerf-mm'),
    inputPhase3Clearance: document.getElementById('input-phase3-clearance'),
    phase3ClearanceUnitLabel: document.getElementById('phase3-clearance-unit-label'),
    clearanceUnitPct: document.getElementById('clearance-unit-pct'),
    clearanceUnitMm: document.getElementById('clearance-unit-mm'),
    btnRunSlicing: document.getElementById('btn-run-slicing'),

    segmentCards: document.getElementById('segment-cards-container'),
    transportPhaseToggle: document.getElementById('transport-phase-toggle'),
    btnPhase3: document.getElementById('btn-phase-3'),
    btnDownloadZipPhase1: document.getElementById('btn-download-zip-phase1'),
    btnDownloadZipPhase2: document.getElementById('btn-download-zip-phase2'),
    btnDownloadZipPhase3: document.getElementById('btn-download-zip-phase3'),
    btnStartNewCase: document.getElementById('btn-start-new-case'),

    loadingOverlay: document.getElementById('loading-overlay'),
    loadingText: document.getElementById('loading-text')
  };

  function sanitizeToken(val, fallback) {
    const cleaned = String(val || '').trim().replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
    return cleaned || fallback;
  }

  /* ----------------------------------------------------
     STEPPER NAVIGATION
  ---------------------------------------------------- */
  function switchTab(tabIndex) {
    [els.tabBtn1, els.tabBtn2, els.tabBtn3].forEach((btn, idx) => {
      btn.classList.toggle('active', idx + 1 === tabIndex);
    });
    [els.tabContent1, els.tabContent2, els.tabContent3].forEach((content, idx) => {
      content.classList.toggle('active', idx + 1 === tabIndex);
    });

    if (tabIndex === 1) {
      viewer.toggleLayer('segments', false);
      viewer.toggleLayer('bone', true);
      viewer.toggleLayer('planes', false);
    } else if (tabIndex === 2) {
      viewer.toggleLayer('segments', false);
      viewer.toggleLayer('bone', true);
      viewer.toggleLayer('planes', true);
      updateCuttingPlanesAndInputs();
    } else if (tabIndex === 3) {
      viewer.toggleLayer('planes', false);
      if (state.sliceData) {
        viewer.toggleLayer('bone', false);
        viewer.toggleLayer('segments', true);
      }
    }
  }

  els.tabBtn1.addEventListener('click', () => switchTab(1));
  els.tabBtn2.addEventListener('click', () => {
    if (!els.tabBtn2.classList.contains('disabled')) switchTab(2);
  });
  els.tabBtn3.addEventListener('click', () => {
    if (!els.tabBtn3.classList.contains('disabled')) switchTab(3);
  });

  /* ----------------------------------------------------
     FILE UPLOAD
  ---------------------------------------------------- */
  function updateActiveBoneHeader() {
    if (!state.patientName) {
      els.activeBoneChip.style.display = 'none';
      els.activeBoneBadge.textContent = '';
      return;
    }
    els.activeBoneChip.style.display = 'inline-flex';
    els.activeBoneBadge.textContent = `${state.patientName} (${state.laterality} ${state.anatomy})`;
  }

  function populateMetadata(parsed, geometry = null) {
    state.currentFile = parsed.filename;
    state.patientName = parsed.patient_name || 'Patient';
    state.laterality = parsed.laterality || 'Right';
    state.anatomy = parsed.anatomy || 'Tibia';
    state.rawGeometry = geometry;
    state.alignedGeometry = null;
    state.alignedFilename = null;
    state.sliceData = null;

    els.inputPatientName.value = state.patientName;
    els.selectAnatomy.value = state.anatomy;
    setLaterality(state.laterality);
    updateActiveBoneHeader();

    els.metaCard.style.display = 'flex';
    els.alignmentCard.style.display = 'none';
    els.btnRunAlignment.disabled = false;
    els.tabBtn2.classList.add('disabled');
    els.tabBtn3.classList.add('disabled');

    showLoading(true, 'Loading 3D mesh...');
    const target = geometry || parsed.mesh_url;
    viewer.loadBoneMesh(target, (meta) => {
      showLoading(false);
      state.ttlMm = meta.ttl;
      els.readoutTtl.textContent = `${meta.ttl.toFixed(1)} mm`;
      viewer.updateRuler(meta.ttl);
    }, (err) => {
      showLoading(false);
      console.error('Failed to load bone mesh:', err);
    });
  }

  function setLaterality(lat) {
    state.laterality = lat;
    els.latOptionRight.classList.toggle('active', lat === 'Right');
    els.latOptionLeft.classList.toggle('active', lat === 'Left');
    updateActiveBoneHeader();
  }

  els.latOptionRight.addEventListener('click', () => setLaterality('Right'));
  els.latOptionLeft.addEventListener('click', () => setLaterality('Left'));
  els.inputPatientName.addEventListener('input', (e) => {
    state.patientName = e.target.value;
    updateActiveBoneHeader();
  });
  els.selectAnatomy.addEventListener('change', (e) => {
    state.anatomy = e.target.value;
    updateActiveBoneHeader();
  });

  els.dropzone.addEventListener('click', () => els.fileInput.click());
  els.dropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    els.dropzone.classList.add('dragover');
  });
  els.dropzone.addEventListener('dragleave', () => els.dropzone.classList.remove('dragover'));
  els.dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    els.dropzone.classList.remove('dragover');
    if (e.dataTransfer.files.length > 0) {
      handleFilesUpload(e.dataTransfer.files);
    }
  });

  els.fileInput.addEventListener('change', (e) => {
    if (e.target.files.length > 0) {
      handleFilesUpload(e.target.files);
    }
  });

  async function handleFilesUpload(files) {
    if (!files || files.length === 0) return;
    const file = files[0];
    if (!file.name.toLowerCase().endsWith('.stl')) {
      alert('Please upload an STL 3D mesh (.stl)');
      return;
    }

    showLoading(true, `Uploading ${file.name}...`);

    try {
      const formData = new FormData();
      formData.append('file', file);
      const res = await fetch('/api/upload', {
        method: 'POST',
        body: formData
      });
      if (res.ok) {
        const data = await res.json();
        if (data.success && data.uploaded && data.uploaded.length > 0) {
          showLoading(false);
          populateMetadata(data.uploaded[0], null);
          return;
        }
      }
    } catch (err) {
      console.log('Backend upload unavailable, falling back to client parser:', err);
    }

    const reader = new FileReader();
    reader.onload = function (e) {
      try {
        const buffer = e.target.result;
        const geometry = viewer.stlLoader.parse(buffer);
        const parsed = ClientEngine.parseBoneFilename(file.name);
        parsed.filename = file.name;
        parsed.size_kb = Math.round((file.size / 1024) * 10) / 10;
        showLoading(false);
        populateMetadata(parsed, geometry);
      } catch (err) {
        showLoading(false);
        console.error('Client parsing error:', err);
        alert('Could not parse STL mesh: ' + err.message);
      }
    };
    reader.onerror = function () {
      showLoading(false);
      alert('Failed to read file.');
    };
    reader.readAsArrayBuffer(file);
  }

  /* ----------------------------------------------------
     MODULE 1: ALIGNMENT & Z-ORIGIN REGISTRATION
  ---------------------------------------------------- */
  els.btnRunAlignment.addEventListener('click', async () => {
    if (!state.currentFile && !state.rawGeometry && !viewer.currentMesh) return;

    showLoading(true, 'Executing bone alignment...');

    if (!state.rawGeometry && state.currentFile) {
      try {
        const res = await fetch('/api/align', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            filename: state.currentFile,
            patient_name: state.patientName,
            laterality: state.laterality,
            anatomy: state.anatomy
          })
        });
        if (res.ok) {
          const resp = await res.json();
          if (resp.success) {
            const d = resp.data;
            state.alignedFilename = d.aligned_filename;
            state.alignedMeshUrl = d.mesh_url;
            state.ttlMm = d.ttl_mm;

            els.readoutTtl.textContent = `${d.ttl_mm.toFixed(1)} mm`;
            els.readoutZPlateau.textContent = `${d.proximal_z_origin.toFixed(1)} mm`;
            els.readoutZDistal.textContent = `${d.distal_z_end.toFixed(1)} mm`;
            els.readoutVolume.textContent = d.volume_cm3 ? `${d.volume_cm3} cm³` : 'Calculated';

            els.alignmentCard.style.display = 'flex';
            els.btnDownloadAligned.href = d.download_url;
            els.btnDownloadAligned.download = d.aligned_filename;
            els.tabBtn2.classList.remove('disabled');

            viewer.loadBoneMesh(d.mesh_url, () => {
              viewer.updateRuler(d.ttl_mm);
            });
            showLoading(false);
            return;
          }
        }
      } catch (e) {
        console.log('Backend alignment unavailable, running client engine:', e);
      }
    }

    try {
      const sourceGeo = state.rawGeometry || (viewer.currentMesh ? viewer.currentMesh.geometry : null);
      if (!sourceGeo) throw new Error('No 3D geometry loaded');

      const res = ClientEngine.alignBoneMesh(sourceGeo, state.laterality, state.anatomy);
      state.alignedGeometry = res.geometry;
      state.ttlMm = res.ttl_mm;

      const safePatient = sanitizeToken(state.patientName, 'Patient');
      const safeLat = sanitizeToken(state.laterality, 'Right');
      const safeAnat = sanitizeToken(state.anatomy, 'Tibia');
      state.alignedFilename = `Aligned_${safePatient}_${safeLat}_${safeAnat}_TTL${res.ttl_mm.toFixed(1)}mm.stl`;

      const stlBytes = ClientEngine.createBinarySTL(res.geometry.attributes.position.array);
      const stlBlob = new Blob([stlBytes], { type: 'model/stl' });
      const stlUrl = URL.createObjectURL(stlBlob);
      state.alignedMeshUrl = stlUrl;

      const m = ClientEngine.computeMetrics(res.geometry.attributes.position.array, res.ttl_mm);

      els.readoutTtl.textContent = `${res.ttl_mm.toFixed(1)} mm`;
      els.readoutZPlateau.textContent = `${res.proximal_z_origin.toFixed(1)} mm`;
      els.readoutZDistal.textContent = `${res.distal_z_end.toFixed(1)} mm`;
      els.readoutVolume.textContent = `${m.volume_cm3.toFixed(1)} cm³`;

      els.alignmentCard.style.display = 'flex';
      els.btnDownloadAligned.href = stlUrl;
      els.btnDownloadAligned.download = state.alignedFilename;
      els.tabBtn2.classList.remove('disabled');

      viewer.loadBoneMesh(res.geometry, () => {
        viewer.updateRuler(res.ttl_mm);
      });
      showLoading(false);
    } catch (err) {
      showLoading(false);
      alert('Alignment error: ' + err.message);
    }
  });

  els.btnProceedModule2.addEventListener('click', () => {
    switchTab(2);
  });

  /* ----------------------------------------------------
     MODULE 2: CLINICAL PRESETS & CUTTING INPUTS
  ---------------------------------------------------- */
  function applyPreset(presetType) {
    if (presetType === 'A') {
      state.defectStartPct = 20.0;
      state.defectLengthPct = 25.0;
      state.corticotomyPct = 75.0;
      state.sawKerfMm = 0.0;
      els.presetABtn.classList.add('active');
      els.presetBBtn.classList.remove('active');
    } else if (presetType === 'B') {
      state.defectStartPct = 40.0;
      state.defectLengthPct = 20.0;
      state.corticotomyPct = 20.0;
      state.sawKerfMm = 0.0;
      els.presetBBtn.classList.add('active');
      els.presetABtn.classList.remove('active');
    }
    updateCuttingPlanesAndInputs();
  }

  els.presetABtn.addEventListener('click', () => applyPreset('A'));
  els.presetBBtn.addEventListener('click', () => applyPreset('B'));

  function updateCuttingPlanesAndInputs() {
    const ttl = state.ttlMm;
    els.ttlInputModule2.value = ttl.toFixed(1);

    els.sliderDefectStart.value = state.defectStartPct;
    els.inputDefectStartPct.value = state.defectStartPct.toFixed(1);
    els.inputDefectStartMm.value = ((state.defectStartPct / 100.0) * ttl).toFixed(1);

    els.sliderDefectLength.value = state.defectLengthPct;
    els.inputDefectLengthPct.value = state.defectLengthPct.toFixed(1);
    els.inputDefectLengthMm.value = ((state.defectLengthPct / 100.0) * ttl).toFixed(1);

    const defectEndPct = Math.min(100.0, state.defectStartPct + state.defectLengthPct);
    const defectEndMm = (defectEndPct / 100.0) * ttl;
    els.readoutDefectEndPct.textContent = `${defectEndPct.toFixed(1)}%`;
    els.readoutDefectEndMm.textContent = `${defectEndMm.toFixed(1)} mm`;

    els.sliderCorticotomy.value = state.corticotomyPct;
    els.inputCorticotomyPct.value = state.corticotomyPct.toFixed(1);
    els.inputCorticotomyMm.value = ((state.corticotomyPct / 100.0) * ttl).toFixed(1);

    els.inputSawKerfMm.value = state.sawKerfMm.toFixed(1);

    viewer.updateCuttingPlanes(ttl, state.defectStartPct, state.defectLengthPct, state.corticotomyPct);
  }

  els.sliderDefectStart.addEventListener('input', (e) => {
    state.defectStartPct = parseFloat(e.target.value);
    updateCuttingPlanesAndInputs();
  });
  els.inputDefectStartPct.addEventListener('change', (e) => {
    state.defectStartPct = Math.max(1, Math.min(95, parseFloat(e.target.value) || 20));
    updateCuttingPlanesAndInputs();
  });
  els.inputDefectStartMm.addEventListener('change', (e) => {
    const mm = parseFloat(e.target.value) || 0;
    state.defectStartPct = Math.max(1, Math.min(95, (mm / state.ttlMm) * 100.0));
    updateCuttingPlanesAndInputs();
  });

  els.sliderDefectLength.addEventListener('input', (e) => {
    state.defectLengthPct = parseFloat(e.target.value);
    updateCuttingPlanesAndInputs();
  });
  els.inputDefectLengthPct.addEventListener('change', (e) => {
    state.defectLengthPct = Math.max(1, Math.min(60, parseFloat(e.target.value) || 25));
    updateCuttingPlanesAndInputs();
  });
  els.inputDefectLengthMm.addEventListener('change', (e) => {
    const mm = parseFloat(e.target.value) || 0;
    state.defectLengthPct = Math.max(1, Math.min(60, (mm / state.ttlMm) * 100.0));
    updateCuttingPlanesAndInputs();
  });

  els.sliderCorticotomy.addEventListener('input', (e) => {
    state.corticotomyPct = parseFloat(e.target.value);
    updateCuttingPlanesAndInputs();
  });
  els.inputCorticotomyPct.addEventListener('change', (e) => {
    state.corticotomyPct = Math.max(1, Math.min(99, parseFloat(e.target.value) || 75));
    updateCuttingPlanesAndInputs();
  });
  els.inputCorticotomyMm.addEventListener('change', (e) => {
    const mm = parseFloat(e.target.value) || 0;
    state.corticotomyPct = Math.max(1, Math.min(99, (mm / state.ttlMm) * 100.0));
    updateCuttingPlanesAndInputs();
  });

  els.inputSawKerfMm.addEventListener('change', (e) => {
    state.sawKerfMm = Math.max(0, parseFloat(e.target.value) || 0);
  });

  function setClearanceUnit(unit) {
    state.clearanceUnit = unit === 'mm' ? 'mm' : 'pct';
    els.clearanceUnitPct.classList.toggle('active', state.clearanceUnit === 'pct');
    els.clearanceUnitMm.classList.toggle('active', state.clearanceUnit === 'mm');
    els.phase3ClearanceUnitLabel.textContent = state.clearanceUnit === 'pct' ? '%' : 'mm';
    els.inputPhase3Clearance.step = state.clearanceUnit === 'pct' ? '0.1' : '0.5';
  }

  els.clearanceUnitPct.addEventListener('click', () => setClearanceUnit('pct'));
  els.clearanceUnitMm.addEventListener('click', () => setClearanceUnit('mm'));
  els.inputPhase3Clearance.addEventListener('change', (e) => {
    const parsed = parseFloat(e.target.value);
    state.clearanceValue = Number.isFinite(parsed) ? Math.max(0, parsed) : 0.5;
    e.target.value = state.clearanceValue;
  });

  els.ttlInputModule2.addEventListener('change', (e) => {
    const newTtl = parseFloat(e.target.value);
    if (newTtl && newTtl > 50 && newTtl < 800) {
      state.ttlMm = newTtl;
      viewer.updateRuler(newTtl);
      updateCuttingPlanesAndInputs();
    }
  });

  /* ----------------------------------------------------
     MODULE 2: EXECUTE CORTICOTOMY SLICING
  ---------------------------------------------------- */
  els.btnRunSlicing.addEventListener('click', async () => {
    if (!state.alignedFilename && !state.alignedGeometry) {
      alert('Please execute alignment in Step 1 first.');
      return;
    }

    const parsedClearance = parseFloat(els.inputPhase3Clearance.value);
    state.clearanceValue = Number.isFinite(parsedClearance) ? Math.max(0, parsedClearance) : 0.5;

    showLoading(true, 'Executing watertight slicing...');

    if (!state.alignedGeometry && state.alignedFilename) {
      try {
        const res = await fetch('/api/slice', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            aligned_filename: state.alignedFilename,
            ttl_mm: state.ttlMm,
            defect_start_pct: state.defectStartPct,
            defect_length_pct: state.defectLengthPct,
            corticotomy_pct: state.corticotomyPct,
            saw_kerf_mm: state.sawKerfMm,
            clearance_value: state.clearanceValue,
            clearance_unit: state.clearanceUnit,
            patient_name: state.patientName,
            laterality: state.laterality,
            anatomy: state.anatomy
          })
        });
        if (res.ok) {
          const resp = await res.json();
          if (resp.success) {
            showLoading(false);
            state.sliceData = resp.data;
            renderSlicingResults(resp.data);
            switchTab(3);

            const meshUrls = {
              proximal: resp.data.segments.proximal.mesh_url,
              transport: resp.data.segments.transport.mesh_url,
              distal: resp.data.segments.distal.mesh_url
            };
            viewer.loadSegmentedMeshes(meshUrls, () => {
              selectTransportPhase('phase_1');
            });
            return;
          }
        }
      } catch (err) {
        console.log('Backend slicing unavailable, falling back to client-side engine:', err);
      }
    }

    try {
      const geo = state.alignedGeometry || (viewer.currentMesh ? viewer.currentMesh.geometry : null);
      if (!geo) throw new Error('No aligned 3D geometry found');

      const sliceRes = ClientEngine.executeCorticotomySlicing(
        geo,
        state.ttlMm,
        state.defectStartPct,
        state.defectLengthPct,
        state.corticotomyPct,
        state.sawKerfMm,
        state.alignedFilename || 'bone.stl',
        state.clearanceValue,
        state.clearanceUnit,
        state.patientName,
        state.laterality,
        state.anatomy
      );

      showLoading(false);
      state.sliceData = sliceRes;
      renderSlicingResults(sliceRes);
      switchTab(3);

      viewer.loadSegmentedMeshes(sliceRes.geometries, () => {
        selectTransportPhase('phase_1');
      });
    } catch (err) {
      showLoading(false);
      console.error('Client slicing failed:', err);
      alert('Slicing error: ' + err.message);
    }
  });

  /* ----------------------------------------------------
     MODULE 3: RENDER SEGMENT BREAKDOWN & 3 PHASE ZIPS
  ---------------------------------------------------- */
  function renderSlicingResults(data) {
    els.segmentCards.innerHTML = '';

    const segmentsConfig = [
      { key: 'proximal', name: 'Proximal segment', dotClass: 'proximal' },
      { key: 'transport', name: 'Transport segment', dotClass: 'transport' },
      { key: 'distal', name: 'Distal segment', dotClass: 'distal' }
    ];

    segmentsConfig.forEach(cfg => {
      const seg = data.segments[cfg.key];
      const m = seg.metrics;
      const isTransport = cfg.key === 'transport';
      const phases = data.transport_phases && data.transport_phases.phases;
      const activePhaseInfo = (isTransport && phases && phases[state.activeTransportPhase]) ? phases[state.activeTransportPhase] : null;
      const downloadUrl = activePhaseInfo ? activePhaseInfo.download_url : seg.download_url;
      const downloadName = activePhaseInfo ? activePhaseInfo.stl_filename : seg.filename;

      const card = document.createElement('div');
      card.className = 'ui-card';
      card.innerHTML = `
        <div class="card-title">
          <span><span class="segment-dot ${cfg.dotClass}"></span>${cfg.name}</span>
          <span class="metric-val">${m.length_pct}%</span>
        </div>
        <div>
          <div class="metric-row">
            <span class="metric-label">Length</span>
            <span class="metric-val">${m.length_mm} mm</span>
          </div>
          <div class="metric-row">
            <span class="metric-label">Z span</span>
            <span class="metric-val">${m.z_max} to ${m.z_min} mm</span>
          </div>
          <div class="metric-row">
            <span class="metric-label">Watertight</span>
            <span class="metric-val ${m.is_watertight ? 'highlight-success' : 'highlight-warning'}">${m.is_watertight ? 'Yes' : 'No'}</span>
          </div>
          <div class="metric-row">
            <span class="metric-label">Volume</span>
            <span class="metric-val">${m.volume_cm3} cm³</span>
          </div>
        </div>
        <a ${isTransport ? 'id="btn-download-transport-stl"' : ''} href="${downloadUrl}" download="${downloadName}" class="btn-secondary">
          Download STL
        </a>
      `;
      els.segmentCards.appendChild(card);
    });

    const defectCard = document.createElement('div');
    defectCard.className = 'ui-card';
    defectCard.innerHTML = `
      <div class="card-title">
        <span><span class="segment-dot defect"></span>Defect void</span>
        <span class="metric-val highlight-error">${data.defect.length_pct}%</span>
      </div>
      <div>
        <div class="metric-row">
          <span class="metric-label">Gap length</span>
          <span class="metric-val highlight-error">${data.defect.length_mm} mm</span>
        </div>
        <div class="metric-row">
          <span class="metric-label">Defect Z span</span>
          <span class="metric-val">${data.planes.defect_start.z_coord} to ${data.planes.defect_end.z_coord} mm</span>
        </div>
        <div class="metric-row">
          <span class="metric-label">Excised volume</span>
          <span class="metric-val">${data.defect.volume_cm3} cm³</span>
        </div>
      </div>
    `;
    els.segmentCards.appendChild(defectCard);

    if (data.transport_phases && data.transport_phases.phases) {
      const tp = data.transport_phases;
      const p1 = tp.phases.phase_1;
      const p2 = tp.phases.phase_2;
      const p3 = tp.phases.phase_3;
      const p3PctText = Number(Number(tp.phase3_pct).toFixed(1));

      els.btnPhase3.textContent = `Phase 3 (${p3PctText}%)`;
      els.transportPhaseToggle.style.display = 'flex';
      state.activeTransportPhase = 'phase_1';
      els.transportPhaseToggle.querySelectorAll('[data-phase]').forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.phase === 'phase_1');
      });

      els.btnDownloadZipPhase1.href = p1.zip_download_url;
      els.btnDownloadZipPhase1.download = p1.zip_filename;
      els.btnDownloadZipPhase1.textContent = 'Download Phase 1 ZIP (0%)';

      els.btnDownloadZipPhase2.href = p2.zip_download_url;
      els.btnDownloadZipPhase2.download = p2.zip_filename;
      els.btnDownloadZipPhase2.textContent = 'Download Phase 2 ZIP (50%)';

      els.btnDownloadZipPhase3.href = p3.zip_download_url;
      els.btnDownloadZipPhase3.download = p3.zip_filename;
      els.btnDownloadZipPhase3.textContent = `Download Phase 3 ZIP (${p3PctText}%)`;
    } else {
      els.transportPhaseToggle.style.display = 'none';
    }

    els.tabBtn3.classList.remove('disabled');
  }

  function selectTransportPhase(phaseKey) {
    if (!state.sliceData || !state.sliceData.transport_phases) return;
    const phases = state.sliceData.transport_phases.phases;
    const phaseInfo = phases && phases[phaseKey];
    if (!phaseInfo) return;

    state.activeTransportPhase = phaseKey;
    els.transportPhaseToggle.querySelectorAll('[data-phase]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.phase === phaseKey);
    });

    viewer.setTransportDisplacement(Number(phaseInfo.dz_mm || 0));

    const transportBtn = document.getElementById('btn-download-transport-stl');
    if (transportBtn) {
      transportBtn.href = phaseInfo.download_url;
      transportBtn.download = phaseInfo.stl_filename;
    }
  }

  els.transportPhaseToggle.querySelectorAll('[data-phase]').forEach((btn) => {
    btn.addEventListener('click', () => selectTransportPhase(btn.dataset.phase));
  });

  els.btnStartNewCase.addEventListener('click', () => {
    viewer.clearAllMeshes();
    state.currentFile = null;
    state.patientName = '';
    state.rawGeometry = null;
    state.alignedGeometry = null;
    state.alignedFilename = null;
    state.alignedMeshUrl = null;
    state.sliceData = null;
    state.activeTransportPhase = 'phase_1';

    updateActiveBoneHeader();
    els.fileInput.value = '';
    els.metaCard.style.display = 'none';
    els.alignmentCard.style.display = 'none';
    els.transportPhaseToggle.style.display = 'none';
    els.btnRunAlignment.disabled = true;
    els.tabBtn2.classList.add('disabled');
    els.tabBtn3.classList.add('disabled');
    switchTab(1);
  });

  /* ----------------------------------------------------
     VIEWPORT TOOLBAR CONTROLS
  ---------------------------------------------------- */
  document.getElementById('view-front-btn').addEventListener('click', () => viewer.setView('anterior'));
  document.getElementById('view-side-btn').addEventListener('click', () => viewer.setView('lateral'));
  document.getElementById('view-top-btn').addEventListener('click', () => viewer.setView('proximal'));
  document.getElementById('view-iso-btn').addEventListener('click', () => viewer.setView('iso'));

  document.getElementById('toggle-planes').addEventListener('change', (e) => {
    viewer.toggleLayer('planes', e.target.checked);
  });
  document.getElementById('toggle-ruler').addEventListener('change', (e) => {
    viewer.toggleLayer('ruler', e.target.checked);
  });
  document.getElementById('toggle-wireframe').addEventListener('change', (e) => {
    viewer.toggleLayer('wireframe', e.target.checked);
  });

  function showLoading(show, message = 'Processing...') {
    els.loadingText.textContent = message;
    els.loadingOverlay.classList.toggle('active', show);
  }
});
