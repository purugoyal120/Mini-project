import React, { useState, useEffect, useRef } from 'react';

const SYNC_STORAGE_KEY = 'apibridge_sync_state';

const readStoredSyncState = () => {
  try {
    const raw = sessionStorage.getItem(SYNC_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === 'object' && parsed.revision && parsed.snapshot) {
      return parsed;
    }
  } catch {}
  return null;
};

export default function App() {
  const initialSync = readStoredSyncState();
  const revisionRef = useRef(initialSync?.revision || null);
  const snapshotRef = useRef(initialSync?.snapshot || null);

  const [activeTab, setActiveTab] = useState('dashboard');
  const [stats, setStats] = useState({
    total_apis: 0,
    total_versions: 0,
    total_changes: 0,
    breaking_changes: 0,
    non_breaking_changes: 0,
    total_adapters: 0,
    recent_activities: []
  });
  const [apis, setApis] = useState([]);
  const [selectedApiId, setSelectedApiId] = useState('1');
  const [versions, setVersions] = useState([]);
  const [diffResult, setDiffResult] = useState(null);
  const [adapters, setAdapters] = useState([]);
  const [selectedAdapter, setSelectedAdapter] = useState(null);
  const [editedAdapterCode, setEditedAdapterCode] = useState('');
  const [testRuns, setTestRuns] = useState([]);
  const [testSummary, setTestSummary] = useState({ pass_rate: 100, total_runs: 0 });
  const [loading, setLoading] = useState(false);
  const [notification, setNotification] = useState(null);

  // Raw Spec Modal
  const [specViewerContent, setSpecViewerContent] = useState(null);

  // Registration & Upload Forms
  const [newApiName, setNewApiName] = useState('');
  const [newApiDesc, setNewApiDesc] = useState('');
  const [newApiBaseUrl, setNewApiBaseUrl] = useState('');
  const [editBaseUrl, setEditBaseUrl] = useState('');
  const [uploadVersionTag, setUploadVersionTag] = useState('');
  const [uploadSpecContent, setUploadSpecContent] = useState('');
  const [uploadFile, setUploadFile] = useState(null);
  const [uploadFeedback, setUploadFeedback] = useState(null);
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef(null);
  const [diffOldVer, setDiffOldVer] = useState('');
  const [diffNewVer, setDiffNewVer] = useState('');

  // Custom Adapter Synthesis Form
  const [customOldEp, setCustomOldEp] = useState('');
  const [customNewEp, setCustomNewEp] = useState('');
  const [customMethod, setCustomMethod] = useState('GET');
  const [customMappingsStr, setCustomMappingsStr] = useState('');

  // Dual Proxy Tester States
  const [proxyMethod, setProxyMethod] = useState('GET');
  const [proxyPath, setProxyPath] = useState('/users');
  const [proxyBody, setProxyBody] = useState('');
  const [directResponse, setDirectResponse] = useState(null);
  const [directLoading, setDirectLoading] = useState(false);
  const [proxyResponse, setProxyResponse] = useState(null);
  const [proxyLoading, setProxyLoading] = useState(false);

  // AI Engine & Semantic Analysis States
  const readAiConfig = () => {
    try {
      const raw = sessionStorage.getItem('apibridge_ai_config');
      if (raw) return JSON.parse(raw);
    } catch {}
    return { provider: 'auto', apiKey: '' };
  };
  const initAi = readAiConfig();
  const aiConfigRef = useRef(initAi);
  const [aiModalOpen, setAiModalOpen] = useState(false);
  const [aiProvider, setAiProvider] = useState(initAi.provider || 'auto');
  const [aiApiKey, setAiApiKey] = useState(initAi.apiKey || '');
  const [aiStatus, setAiStatus] = useState({ llm_configured: false, engine_name: 'Built-in Semantic AI Engine', mode: 'Local Semantic NLP' });
  const [aiAnalysis, setAiAnalysis] = useState(null);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiSuggestInfo, setAiSuggestInfo] = useState(null);
  const [autoPilotApprove, setAutoPilotApprove] = useState(true);
  const [autonomousSummary, setAutonomousSummary] = useState(null);

  const notify = (msg, type = 'success') => {
    setNotification({ msg, type });
    setTimeout(() => setNotification(null), 4000);
  };

  const persistSyncState = (revision, snapshot = snapshotRef.current) => {
    if (revision) {
      revisionRef.current = revision;
    }
    if (snapshot) {
      snapshotRef.current = revision ? { ...snapshot, revision } : snapshot;
    }
    try {
      if (revisionRef.current && snapshotRef.current) {
        sessionStorage.setItem(
          SYNC_STORAGE_KEY,
          JSON.stringify({ revision: revisionRef.current, snapshot: snapshotRef.current })
        );
      }
    } catch {}
  };

  const apiFetch = async (url, options = {}, retries = 6) => {
    const headers = { ...(options.headers || {}) };
    if (revisionRef.current) {
      headers['X-APIBridge-Revision'] = revisionRef.current;
    }
    if (aiConfigRef.current?.apiKey) {
      headers['X-AI-Api-Key'] = aiConfigRef.current.apiKey;
      headers['X-AI-Provider'] = aiConfigRef.current.provider || 'auto';
    }
    const res = await fetch(url, { ...options, headers, cache: 'no-store' });

    if (res.status === 409 && snapshotRef.current && retries > 0) {
      let errBody = null;
      try {
        errBody = await res.clone().json();
      } catch {}
      if (errBody?.code === 'RESYNC_REQUIRED') {
        try {
          await fetch('/api/state/import', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            cache: 'no-store',
            body: JSON.stringify({ snapshot: snapshotRef.current }),
          });
        } catch {}
        return apiFetch(url, options, retries - 1);
      }
    }

    const respRev = res.headers.get('x-apibridge-revision');
    if (res.ok && respRev) {
      persistSyncState(respRev, snapshotRef.current);
    }
    return res;
  };

  const syncVersionsFromSnapshot = (apiId, snapshotObj) => {
    if (!apiId || !snapshotObj?.spec_versions) {
      setVersions([]);
      setDiffOldVer('');
      setDiffNewVer('');
      return;
    }
    const list = snapshotObj.spec_versions
      .filter(v => v.api_id.toString() === apiId.toString())
      .sort((a, b) => b.id - a.id);
    setVersions(list);
    if (list.length >= 2) {
      setDiffOldVer(list[list.length - 1].id.toString());
      setDiffNewVer(list[0].id.toString());
    } else if (list.length === 1) {
      setDiffOldVer(list[0].id.toString());
      setDiffNewVer(list[0].id.toString());
    } else {
      setDiffOldVer('');
      setDiffNewVer('');
    }
  };

  const upsertSnapshotAdapter = (adp) => {
    if (!snapshotRef.current || !adp) return;
    const rev = revisionRef.current || snapshotRef.current.revision;
    const existing = snapshotRef.current.adapters || [];
    const nextAdapters = existing.some(a => a.id === adp.id)
      ? existing.map(a => (a.id === adp.id ? adp : a))
      : [adp, ...existing];
    persistSyncState(rev, { ...snapshotRef.current, revision: rev, adapters: nextAdapters });
  };

  const fetchAiStatus = async () => {
    try {
      const res = await apiFetch('/api/ai/status');
      if (res.ok) {
        setAiStatus(await res.json());
      }
    } catch {}
  };

  const handleSaveAiConfig = async (clearKey = false) => {
    const nextCfg = clearKey
      ? { provider: 'auto', apiKey: '' }
      : { provider: aiProvider, apiKey: aiApiKey.trim() };
    if (clearKey) {
      setAiProvider('auto');
      setAiApiKey('');
    }
    aiConfigRef.current = nextCfg;
    try {
      sessionStorage.setItem('apibridge_ai_config', JSON.stringify(nextCfg));
    } catch {}

    setAiLoading(true);
    try {
      await fetchAiStatus();
      if (nextCfg.apiKey) {
        const res = await apiFetch('/api/ai/test-connection', { method: 'POST' });
        const data = await res.json();
        if (res.ok && data.connected) {
          notify(data.message);
          setAiModalOpen(false);
        } else {
          notify(data.detail || data.message || 'Invalid LLM key', 'error');
        }
      } else {
        notify('Switched to Built-in Semantic AI Engine');
        setAiModalOpen(false);
      }
    } catch {
      notify('Could not verify AI settings', 'error');
    } finally {
      setAiLoading(false);
    }
  };

  const handleAnalyzeWithAi = async () => {
    if (!selectedApiId) return;
    setAiLoading(true);
    try {
      const res = await apiFetch('/api/ai/analyze-diff', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          api_id: parseInt(selectedApiId, 10),
          old_version_id: diffOldVer ? parseInt(diffOldVer, 10) : null,
          new_version_id: diffNewVer ? parseInt(diffNewVer, 10) : null,
        }),
      });
      if (res.ok) {
        const data = await res.json();
        setAiAnalysis(data);
        notify(`AI Analysis complete via ${data.engine}`);
      } else {
        const err = await res.json();
        notify(err.detail || 'AI analysis requires v1 and v2 specs', 'error');
      }
    } catch {
      notify('AI analysis error', 'error');
    } finally {
      setAiLoading(false);
    }
  };

  const handleSuggestMapping = async () => {
    if (!selectedApiId) {
      notify('Select a service first', 'error');
      return;
    }
    setAiLoading(true);
    try {
      const res = await apiFetch('/api/ai/suggest-mapping', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_id: parseInt(selectedApiId, 10) }),
      });
      if (res.ok) {
        const data = await res.json();
        setCustomMethod(data.method || 'GET');
        setCustomOldEp(data.old_endpoint || '');
        setCustomNewEp(data.new_endpoint || '');
        const pairs = Object.entries(data.field_mappings || {}).map(([k, v]) => `${k}:${v}`);
        setCustomMappingsStr(pairs.join(', '));
        setAiSuggestInfo(data);
        notify(`AI suggested ${data.old_endpoint} → ${data.new_endpoint} (${data.confidence_percent}% match via ${data.engine})`);
      } else {
        const err = await res.json();
        notify(err.detail || 'Upload v1 and v2 specs first for AI auto-detect', 'error');
      }
    } catch {
      notify('AI suggestion request failed', 'error');
    } finally {
      setAiLoading(false);
    }
  };

  const handleRunAutonomousPipeline = async (targetApiId = selectedApiId, approveFlag = autoPilotApprove) => {
    if (!targetApiId) {
      notify('Select or register a service first', 'error');
      return;
    }
    setAiLoading(true);
    try {
      const res = await apiFetch('/api/ai/autonomous-pipeline', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_id: parseInt(targetApiId, 10), auto_approve: approveFlag }),
      });
      if (res.ok) {
        const data = await res.json();
        if (data.snapshot) {
          persistSyncState(data.revision || data.snapshot.revision, data.snapshot);
        }
        setAiAnalysis(data.ai_analysis);
        setSelectedAdapter(data.adapter);
        if (data.adapter?.old_endpoint) setProxyPath(data.adapter.old_endpoint);
        if (data.adapter?.method) setProxyMethod(data.adapter.method);
        setAutonomousSummary(data);
        await fetchDashboardData(targetApiId.toString());
        notify(
          `Autonomous AI Pipeline complete: ${data.breaking_count} breaking change(s), Adapter #${data.adapter.id} (${data.adapter.status}), ${data.test_summary.passed}/${data.test_summary.total} tests passed`
        );
      } else {
        const err = await res.json();
        notify(err.detail || 'Autonomous pipeline failed', 'error');
      }
    } catch {
      notify('Autonomous pipeline request failed', 'error');
    } finally {
      setAiLoading(false);
    }
  };

  const handleAiGenerateSpecsOnly = async () => {
    if (!selectedApiId) {
      notify('Register a service on the left first', 'error');
      return;
    }
    setAiLoading(true);
    try {
      const genRes = await apiFetch('/api/ai/generate-contracts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_id: parseInt(selectedApiId, 10) }),
      });
      if (!genRes.ok) {
        const err = await genRes.json();
        notify(err.detail || 'Could not generate contracts', 'error');
        return;
      }
      const genData = await genRes.json();
      if (genData.snapshot) {
        persistSyncState(genData.revision || genData.snapshot.revision, genData.snapshot);
      }
      await fetchDashboardData(selectedApiId);
      const msg = `AI generated v1.0.0 & v2.0.0 specs for ${currentApi.name} (${genData.engine}).`;
      setUploadFeedback({ type: 'success', msg });
      notify(msg);
    } catch {
      notify('AI contract generation failed', 'error');
    } finally {
      setAiLoading(false);
    }
  };

  useEffect(() => {
    fetchDashboardData();
    fetchAiStatus();
  }, []);

  const fetchDashboardData = async (overrideApiId = undefined) => {
    try {
      const res = await apiFetch('/api/dashboard/bootstrap');
      if (!res.ok) return;
      const boot = await res.json();

      if (boot.snapshot) {
        persistSyncState(boot.revision || boot.snapshot.revision, boot.snapshot);
      }

      if (boot.stats && typeof boot.stats === 'object' && Array.isArray(boot.stats.recent_activities)) {
        setStats(boot.stats);
      }
      const safeApis = Array.isArray(boot.apis) ? boot.apis : [];
      const safeAdapters = Array.isArray(boot.adapters) ? boot.adapters : [];
      const safeTests = Array.isArray(boot.test_runs) ? boot.test_runs : [];

      setApis(safeApis);
      setAdapters(safeAdapters);
      setTestRuns(safeTests);
      if (boot.test_summary && typeof boot.test_summary === 'object' && typeof boot.test_summary.pass_rate !== 'undefined') {
        setTestSummary(boot.test_summary);
      }

      const candidate = overrideApiId !== undefined ? overrideApiId : selectedApiId;
      let resolvedId = '';
      if (safeApis.length > 0) {
        const matched = candidate && safeApis.find(a => a.id.toString() === candidate.toString());
        resolvedId = matched ? matched.id.toString() : safeApis[0].id.toString();
      }
      setSelectedApiId(resolvedId);
      if (boot.snapshot) {
        syncVersionsFromSnapshot(resolvedId, boot.snapshot);
      }
    } catch (err) {
      console.error('Failed to load dashboard data:', err);
    }
  };

  // Fetch versions & reset per-service viewer state ONLY when selectedApiId changes
  useEffect(() => {
    if (!selectedApiId) {
      setVersions([]);
      setDiffOldVer('');
      setDiffNewVer('');
      setSelectedAdapter(null);
      setProxyPath('');
      return;
    }

    if (snapshotRef.current?.spec_versions) {
      syncVersionsFromSnapshot(selectedApiId, snapshotRef.current);
    } else {
      apiFetch(`/api/apis/${selectedApiId}/versions`)
        .then(r => (r.ok ? r.json() : []))
        .then(data => {
          const list = Array.isArray(data) ? data : [];
          setVersions(list);
          if (list.length >= 2) {
            setDiffOldVer(list[list.length - 1].id.toString());
            setDiffNewVer(list[0].id.toString());
          } else if (list.length === 1) {
            setDiffOldVer(list[0].id.toString());
            setDiffNewVer(list[0].id.toString());
          } else {
            setDiffOldVer('');
            setDiffNewVer('');
          }
        })
        .catch(() => {});
    }

    const serviceAdapters = adapters.filter(a => a.api_id.toString() === selectedApiId.toString());
    const preferred = serviceAdapters.find(a => a.status === 'APPROVED') || serviceAdapters[0] || null;
    const selectedObj = apis.find(a => a.id.toString() === selectedApiId.toString());
    setSelectedAdapter(preferred);
    if (preferred) {
      setProxyPath(preferred.old_endpoint);
    } else if (selectedObj?.name === 'E-Commerce Catalog Service') {
      setProxyPath('/products');
    } else if (selectedObj?.name === 'Core Banking Accounts Service') {
      setProxyPath('/accounts');
    } else if (selectedObj?.name === 'User Management Service') {
      setProxyPath('/users');
    } else {
      setProxyPath('');
    }

    setDirectResponse(null);
    setProxyResponse(null);
    setDiffResult(null);
    setAiAnalysis(null);
    setAiSuggestInfo(null);
    setAutonomousSummary(null);
    setUploadFeedback(null);
  }, [selectedApiId]);

  // Keep adapter details & base_url synced on refreshes without overriding user's active selection/input
  useEffect(() => {
    if (!selectedApiId) return;
    const apiObj = apis.find(a => a.id.toString() === selectedApiId.toString());
    setEditBaseUrl(apiObj?.base_url || '');

    const serviceAdapters = adapters.filter(a => a.api_id.toString() === selectedApiId.toString());
    setSelectedAdapter((prev) => {
      if (prev && prev.api_id.toString() === selectedApiId.toString()) {
        return serviceAdapters.find(a => a.id === prev.id) || serviceAdapters[0] || null;
      }
      const preferred = serviceAdapters.find(a => a.status === 'APPROVED') || serviceAdapters[0] || null;
      if (preferred && !proxyPath) {
        setProxyPath(preferred.old_endpoint);
      }
      return preferred;
    });
  }, [selectedApiId, adapters, apis]);

  useEffect(() => {
    setEditedAdapterCode(selectedAdapter?.adapter_code || '');
  }, [selectedAdapter]);

  const currentApi = apis.find(a => a.id.toString() === selectedApiId?.toString()) || {
    name: 'No Service Selected',
    id: selectedApiId,
    description: '',
    base_url: null
  };

  const activeApprovedAdapter = adapters.find(
    (a) => a.api_id.toString() === selectedApiId?.toString() && (a.status === 'APPROVED' || a.status === 'ACTIVE')
  );
  const anyAdapterForSelected = adapters.find(
    (a) => a.api_id.toString() === selectedApiId?.toString()
  );

  const handleRegisterApi = async (e) => {
    e.preventDefault();
    if (!newApiName.trim()) {
      notify('Please provide a service name', 'error');
      return;
    }
    try {
      const res = await apiFetch('/api/apis', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: newApiName.trim(),
          description: newApiDesc.trim() || null,
          base_url: newApiBaseUrl.trim() || null,
        }),
      });
      if (res.ok) {
        const created = await res.json();
        const rev = res.headers.get('x-apibridge-revision') || revisionRef.current;
        if (snapshotRef.current) {
          const nextApis = [...(snapshotRef.current.apis || []).filter(a => a.id !== created.id), created];
          persistSyncState(rev, { ...snapshotRef.current, revision: rev, apis: nextApis });
        }
        notify(`Service '${created.name}' registered (ID: ${created.id})`);
        setNewApiName('');
        setNewApiDesc('');
        setNewApiBaseUrl('');
        await fetchDashboardData(created.id.toString());
      } else {
        const err = await res.json();
        notify(err.detail || 'Registration failed', 'error');
      }
    } catch {
      notify('Network connection error', 'error');
    }
  };

  const handleUpdateUpstreamUrl = async (e) => {
    e.preventDefault();
    if (!selectedApiId) return;
    try {
      const res = await apiFetch(`/api/apis/${selectedApiId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ base_url: editBaseUrl.trim() }),
      });
      if (res.ok) {
        const updated = await res.json();
        const rev = res.headers.get('x-apibridge-revision') || revisionRef.current;
        if (snapshotRef.current) {
          const nextApis = (snapshotRef.current.apis || []).map(a => (a.id === updated.id ? updated : a));
          persistSyncState(rev, { ...snapshotRef.current, revision: rev, apis: nextApis });
        }
        notify(editBaseUrl.trim() ? `Upstream URL updated to ${editBaseUrl.trim()}` : 'Switched back to built-in Mock Engine');
        await fetchDashboardData(selectedApiId);
      } else {
        const err = await res.json();
        notify(err.detail || 'Update failed', 'error');
      }
    } catch {
      notify('Failed to update upstream URL', 'error');
    }
  };

  const handleDeleteCurrentApi = async () => {
    if (!selectedApiId) return;
    if (!window.confirm(`Delete '${currentApi.name}' and all its versions/adapters?`)) return;
    const deletedId = parseInt(selectedApiId, 10);
    try {
      const res = await apiFetch(`/api/apis/${selectedApiId}`, { method: 'DELETE' });
      if (res.ok) {
        const rev = res.headers.get('x-apibridge-revision') || revisionRef.current;
        if (snapshotRef.current) {
          persistSyncState(rev, {
            ...snapshotRef.current,
            revision: rev,
            apis: (snapshotRef.current.apis || []).filter(a => a.id !== deletedId),
            spec_versions: (snapshotRef.current.spec_versions || []).filter(v => v.api_id !== deletedId),
            changes: (snapshotRef.current.changes || []).filter(c => c.api_id !== deletedId),
            adapters: (snapshotRef.current.adapters || []).filter(a => a.api_id !== deletedId),
          });
        }
        notify(`Deleted service '${currentApi.name}'`);
        setSelectedApiId('');
        await fetchDashboardData('');
      } else {
        const err = await res.json();
        notify(err.detail || 'Delete failed', 'error');
      }
    } catch {
      notify('Failed to delete service', 'error');
    }
  };

  const handleUploadSpec = async (e) => {
    e.preventDefault();
    setUploadFeedback(null);
    if (!selectedApiId) {
      const msg = 'Please select or register an API service first.';
      setUploadFeedback({ type: 'error', msg });
      notify(msg, 'error');
      return;
    }
    if (!uploadVersionTag.trim()) {
      const msg = 'Please enter a Version Tag (e.g. 1.0.0 or 2.0.0).';
      setUploadFeedback({ type: 'error', msg });
      notify(msg, 'error');
      return;
    }

    setUploading(true);
    try {
      let res;
      let rawSpecText = '';
      if (uploadFile) {
        rawSpecText = await uploadFile.text();
        const formData = new FormData();
        formData.append('version_tag', uploadVersionTag.trim());
        formData.append('file', uploadFile);
        res = await apiFetch(`/api/apis/${selectedApiId}/versions/upload-file`, {
          method: 'POST',
          body: formData,
        });
      } else {
        if (!uploadSpecContent.trim()) {
          const msg = 'Paste OpenAPI JSON/YAML content or select a .json/.yaml file.';
          setUploadFeedback({ type: 'error', msg });
          notify(msg, 'error');
          return;
        }
        rawSpecText = uploadSpecContent.trim();
        res = await apiFetch(`/api/apis/${selectedApiId}/versions`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ version_tag: uploadVersionTag.trim(), spec_content: rawSpecText }),
        });
      }

      if (res.ok) {
        const createdVer = await res.json();
        const rev = res.headers.get('x-apibridge-revision') || revisionRef.current;
        if (snapshotRef.current) {
          const nextVersions = [
            ...(snapshotRef.current.spec_versions || []).filter(v => v.id !== createdVer.id),
            {
              id: createdVer.id,
              api_id: createdVer.api_id,
              version_tag: createdVer.version_tag,
              raw_spec: rawSpecText,
              created_at: createdVer.created_at,
            },
          ];
          persistSyncState(rev, { ...snapshotRef.current, revision: rev, spec_versions: nextVersions });
        }
        const tag = uploadVersionTag.trim();
        const msg = `Version '${tag}' uploaded and indexed for ${currentApi.name}.`;
        setUploadFeedback({ type: 'success', msg });
        notify(msg);
        setUploadVersionTag('');
        setUploadSpecContent('');
        setUploadFile(null);
        if (fileInputRef.current) fileInputRef.current.value = '';

        await fetchDashboardData(selectedApiId);
      } else {
        let errDetail = 'Upload failed';
        try {
          const err = await res.json();
          errDetail = err.detail || errDetail;
        } catch {
          errDetail = `Server error (HTTP ${res.status})`;
        }
        setUploadFeedback({ type: 'error', msg: errDetail });
        notify(errDetail, 'error');
      }
    } catch {
      const msg = 'Upload request failed — check that the backend server is running.';
      setUploadFeedback({ type: 'error', msg });
      notify(msg, 'error');
    } finally {
      setUploading(false);
    }
  };

  const handleInspectSpec = async (versionId, versionTag) => {
    try {
      const cachedVer = snapshotRef.current?.spec_versions?.find(
        v => v.id === versionId && v.api_id.toString() === selectedApiId?.toString()
      );
      if (cachedVer?.raw_spec) {
        setSpecViewerContent({ tag: versionTag, spec: cachedVer.raw_spec });
        return;
      }
      const res = await apiFetch(`/api/apis/${selectedApiId}/versions/${versionId}`);
      if (res.ok) {
        const data = await res.json();
        setSpecViewerContent({ tag: versionTag, spec: data.raw_spec });
      } else {
        notify('Could not load contract content', 'error');
      }
    } catch {
      notify('Failed to load spec', 'error');
    }
  };

  const handleRunDiff = async () => {
    if (!selectedApiId || !diffOldVer || !diffNewVer) {
      notify('Select both base and target versions', 'error');
      return;
    }
    setLoading(true);
    const apiNum = parseInt(selectedApiId, 10);
    const oldNum = parseInt(diffOldVer, 10);
    const newNum = parseInt(diffNewVer, 10);
    try {
      const res = await apiFetch('/api/changes/diff', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          api_id: apiNum,
          old_version_id: oldNum,
          new_version_id: newNum,
        }),
      });
      if (res.ok) {
        const data = await res.json();
        const rev = res.headers.get('x-apibridge-revision') || revisionRef.current;
        if (snapshotRef.current) {
          const filtered = (snapshotRef.current.changes || []).filter(
            c => !(c.api_id === apiNum && c.old_version_id === oldNum && c.new_version_id === newNum)
          );
          const added = (data.changes || []).map(c => ({
            ...c,
            api_id: apiNum,
            old_version_id: oldNum,
            new_version_id: newNum,
          }));
          persistSyncState(rev, { ...snapshotRef.current, revision: rev, changes: [...filtered, ...added] });
        }
        setDiffResult(data);
        notify(`AST Diff complete: ${data.summary.breaking} breaking changes detected`);
        await fetchDashboardData(selectedApiId);
        handleAnalyzeWithAi();
      } else {
        const err = await res.json();
        notify(err.detail || 'Diff failed', 'error');
      }
    } catch {
      notify('Diff operation error', 'error');
    } finally {
      setLoading(false);
    }
  };

  const handleGenerateAdapterDynamic = async (oldEp, newEp, method = 'GET', fieldMappings = null) => {
    setLoading(true);
    try {
      const payload = {
        api_id: parseInt(selectedApiId, 10),
        old_endpoint: oldEp,
        new_endpoint: newEp,
        method: method,
      };
      if (fieldMappings) {
        payload.field_mappings = fieldMappings;
      }
      const res = await apiFetch('/api/adapters/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        const adp = await res.json();
        upsertSnapshotAdapter(adp);
        setSelectedAdapter(adp);
        notify(`Synthesized Adapter #${adp.id}: ${adp.old_endpoint} → ${adp.new_endpoint}`);
        setActiveTab('adapters');
        await fetchDashboardData(selectedApiId);
      } else {
        const err = await res.json();
        notify(err.detail || 'Failed to generate adapter', 'error');
      }
    } catch {
      notify('Adapter generation error', 'error');
    } finally {
      setLoading(false);
    }
  };

  const handleSaveAdapterCode = async () => {
    if (!selectedAdapter) return;
    try {
      const res = await apiFetch(`/api/adapters/${selectedAdapter.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ adapter_code: editedAdapterCode }),
      });
      if (res.ok) {
        const updated = await res.json();
        upsertSnapshotAdapter(updated);
        setSelectedAdapter(updated);
        notify(`Adapter #${updated.id} saved & passed AST security validation`);
        await fetchDashboardData(selectedApiId);
      } else {
        const err = await res.json();
        notify(err.detail || 'Code validation failed', 'error');
      }
    } catch {
      notify('Failed to save adapter code', 'error');
    }
  };

  const handleApproveAdapter = async (adapterId) => {
    try {
      const res = await apiFetch(`/api/adapters/${adapterId}/approve`, { method: 'POST' });
      if (res.ok) {
        const updated = await res.json();
        upsertSnapshotAdapter(updated);
        notify(`Adapter #${adapterId} approved and active in proxy`);
        setSelectedAdapter(updated);
        if (updated.old_endpoint) setProxyPath(updated.old_endpoint);
        if (updated.method) setProxyMethod(updated.method);
        await fetchDashboardData(selectedApiId);
      }
    } catch {
      notify('Approval request failed', 'error');
    }
  };

  const handleRejectAdapter = async (adapterId) => {
    try {
      const res = await apiFetch(`/api/adapters/${adapterId}/reject`, { method: 'POST' });
      if (res.ok) {
        const updated = await res.json();
        upsertSnapshotAdapter(updated);
        notify(`Adapter #${adapterId} rejected and deactivated`);
        setSelectedAdapter(updated);
        if (updated.old_endpoint) setProxyPath(updated.old_endpoint);
        if (updated.method) setProxyMethod(updated.method);
        await fetchDashboardData(selectedApiId);
      }
    } catch {
      notify('Reject request failed', 'error');
    }
  };

  const handleTriggerTests = async () => {
    setLoading(true);
    try {
      const url = selectedApiId ? `/api/tests/run?api_id=${selectedApiId}` : '/api/tests/run';
      const res = await apiFetch(url, { method: 'POST' });
      if (res.ok) {
        const data = await res.json();
        const rev = res.headers.get('x-apibridge-revision') || revisionRef.current;
        if (snapshotRef.current && Array.isArray(data.results)) {
          const nextRuns = [
            ...(snapshotRef.current.test_runs || []),
            ...data.results.map(r => ({
              adapter_id: r.adapter_id || null,
              test_name: r.test_name,
              status: r.status,
              details: r.details,
            })),
          ];
          persistSyncState(rev, { ...snapshotRef.current, revision: rev, test_runs: nextRuns });
        }
        notify(`Test Suite Complete: ${data.passed}/${data.total_tests} Passed (${data.pass_rate_percent}%)`, data.failed > 0 ? 'error' : 'success');
        await fetchDashboardData(selectedApiId);
      }
    } catch {
      notify('Test execution failed', 'error');
    } finally {
      setLoading(false);
    }
  };

  const handleResetDatabase = async () => {
    if (!window.confirm('Reset all database tables to blank? You can restore samples or upload custom specs anytime.')) return;
    try {
      const res = await apiFetch('/api/database/reset', { method: 'POST' });
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        const blankSnapshot = data.snapshot || {
          revision: data.revision || revisionRef.current,
          apis: [],
          spec_versions: [],
          changes: [],
          adapters: [],
          test_runs: [],
        };
        persistSyncState(data.revision || blankSnapshot.revision, blankSnapshot);
        notify('Database reset to blank state');
        setStats({
          total_apis: 0,
          total_versions: 0,
          total_changes: 0,
          breaking_changes: 0,
          non_breaking_changes: 0,
          total_adapters: 0,
          recent_activities: []
        });
        setApis([]);
        setSelectedApiId('');
        setVersions([]);
        setDiffOldVer('');
        setDiffNewVer('');
        setDiffResult(null);
        setAdapters([]);
        setSelectedAdapter(null);
        setEditedAdapterCode('');
        setProxyPath('');
        setUploadFeedback(null);
        setDirectResponse(null);
        setProxyResponse(null);
        setTestRuns([]);
        setTestSummary({ pass_rate: 100, total_runs: 0 });
      }
    } catch {
      notify('Reset failed', 'error');
    }
  };

  const handleSeedDatabase = async () => {
    try {
      const res = await apiFetch('/api/database/seed', { method: 'POST' });
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        if (data.snapshot) {
          persistSyncState(data.revision || data.snapshot.revision, data.snapshot);
        }
        notify('Loaded 3 sample services successfully');
        await fetchDashboardData('1');
      } else {
        const err = await res.json().catch(() => ({}));
        notify(err.detail || 'Seed failed', 'error');
      }
    } catch {
      notify('Seed network error', 'error');
    }
  };

  const _buildRequestOptions = () => {
    const opts = { method: proxyMethod, headers: {} };
    if (['POST', 'PUT', 'PATCH'].includes(proxyMethod) && proxyBody.trim()) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = proxyBody.trim();
    }
    return opts;
  };

  const handleTestDirectUpstream = async () => {
    if (!selectedApiId) return;
    setDirectLoading(true);
    const startTime = performance.now();
    const clean = (proxyPath || '').trim();
    const pathFormatted = clean.startsWith('/') ? clean : `/${clean}`;
    const isExternal = Boolean(currentApi.base_url);
    const targetUrl = isExternal
      ? `${currentApi.base_url}${pathFormatted}`
      : `/mock/${selectedApiId}${pathFormatted}`;
    try {
      const res = isExternal
        ? await fetch(targetUrl, _buildRequestOptions())
        : await apiFetch(targetUrl, _buildRequestOptions());
      let data;
      try {
        data = await res.json();
      } catch {
        data = await res.text();
      }
      setDirectResponse({
        status: res.status,
        latencyMs: Math.round(performance.now() - startTime),
        url: targetUrl,
        body: data,
      });
    } catch (e) {
      setDirectResponse({
        status: 502,
        latencyMs: Math.round(performance.now() - startTime),
        url: targetUrl,
        body: { error: e.message },
      });
    } finally {
      setDirectLoading(false);
    }
  };

  const handleTestProxy = async () => {
    if (!selectedApiId) return;
    setProxyLoading(true);
    const startTime = performance.now();
    const clean = (proxyPath || '').trim();
    const pathFormatted = clean.startsWith('/') ? clean : `/${clean}`;
    const url = `/proxy/${selectedApiId}${pathFormatted}`;
    try {
      const res = await apiFetch(url, _buildRequestOptions());
      let data;
      try {
        data = await res.json();
      } catch {
        data = await res.text();
      }
      setProxyResponse({
        status: res.status,
        latencyMs: Math.round(performance.now() - startTime),
        url: url,
        headers: {
          proxied: res.headers.get('x-apibridge-proxied'),
          adapterId: res.headers.get('x-apibridge-adapter-id'),
          originalPath: res.headers.get('x-apibridge-original-path'),
          targetPath: res.headers.get('x-apibridge-target-path'),
          upstreamMode: res.headers.get('x-apibridge-upstream-mode'),
        },
        body: data,
      });
    } catch (e) {
      setProxyResponse({
        status: 500,
        latencyMs: Math.round(performance.now() - startTime),
        url: url,
        body: { error: e.message },
      });
    } finally {
      setProxyLoading(false);
    }
  };

  const fillSampleSpec = (type, version) => {
    if (type === 'users') {
      if (version === '1.0.0') {
        setUploadVersionTag('1.0.0');
        setUploadSpecContent(JSON.stringify({
          openapi: '3.0.0',
          info: { title: 'User Service', version: '1.0.0' },
          paths: {
            '/users': {
              get: {
                summary: 'Get all users',
                responses: {
                  '200': {
                    description: 'User object',
                    content: {
                      'application/json': {
                        schema: {
                          type: 'object',
                          properties: {
                            id: { type: 'integer', example: 1 },
                            name: { type: 'string', example: 'Sugam' }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }, null, 2));
      } else {
        setUploadVersionTag('2.0.0');
        setUploadSpecContent(JSON.stringify({
          openapi: '3.0.0',
          info: { title: 'User Service', version: '2.0.0' },
          paths: {
            '/customers': {
              get: {
                summary: 'Get customers (Renamed from /users)',
                responses: {
                  '200': {
                    description: 'Customer object',
                    content: {
                      'application/json': {
                        schema: {
                          type: 'object',
                          properties: {
                            id: { type: 'integer', example: 1 },
                            full_name: { type: 'string', example: 'Sugam' }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }, null, 2));
      }
    } else if (type === 'products') {
      if (version === '1.0.0') {
        setUploadVersionTag('1.0.0');
        setUploadSpecContent(JSON.stringify({
          openapi: '3.0.0',
          info: { title: 'Products Catalog Service', version: '1.0.0' },
          paths: {
            '/products': {
              get: {
                summary: 'Get products',
                responses: {
                  '200': {
                    description: 'Product object',
                    content: {
                      'application/json': {
                        schema: {
                          type: 'object',
                          properties: {
                            id: { type: 'integer', example: 101 },
                            title: { type: 'string', example: 'Wireless Mouse' },
                            price: { type: 'number', example: 29.99 }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }, null, 2));
      } else {
        setUploadVersionTag('2.0.0');
        setUploadSpecContent(JSON.stringify({
          openapi: '3.0.0',
          info: { title: 'Products Catalog Service', version: '2.0.0' },
          paths: {
            '/items': {
              get: {
                summary: 'Get items (Renamed from /products)',
                responses: {
                  '200': {
                    description: 'Item object',
                    content: {
                      'application/json': {
                        schema: {
                          type: 'object',
                          properties: {
                            id: { type: 'integer', example: 101 },
                            item_name: { type: 'string', example: 'Wireless Mouse' },
                            price: { type: 'number', example: 29.99 }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }, null, 2));
      }
    } else if (type === 'hospital') {
      if (version === '1.0.0') {
        setUploadVersionTag('1.0.0');
        setUploadSpecContent(JSON.stringify({
          openapi: '3.0.0',
          info: { title: 'Hospital Patient API', version: '1.0.0' },
          paths: {
            '/patients': {
              get: {
                summary: 'Get patient record',
                responses: {
                  '200': {
                    description: 'Patient details',
                    content: {
                      'application/json': {
                        schema: {
                          type: 'object',
                          properties: {
                            id: { type: 'integer', example: 501 },
                            patient_name: { type: 'string', example: 'Rohan' },
                            ward: { type: 'string', example: 'ICU-2' }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }, null, 2));
      } else {
        setUploadVersionTag('2.0.0');
        setUploadSpecContent(JSON.stringify({
          openapi: '3.0.0',
          info: { title: 'Hospital Patient API', version: '2.0.0' },
          paths: {
            '/members': {
              get: {
                summary: 'Get admitted member record',
                responses: {
                  '200': {
                    description: 'Member details',
                    content: {
                      'application/json': {
                        schema: {
                          type: 'object',
                          properties: {
                            id: { type: 'integer', example: 501 },
                            member_name: { type: 'string', example: 'Rohan' },
                            ward: { type: 'string', example: 'ICU-2' }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }, null, 2));
      }
    }
    setUploadFile(null);
    if (fileInputRef.current) fileInputRef.current.value = '';
    setUploadFeedback(null);
    notify(`Filled ${type} v${version} into form`);
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-800 flex flex-col font-sans antialiased">
      {notification && (
        <div className={`fixed top-4 right-4 z-50 px-4 py-2.5 rounded-lg shadow-md text-xs font-semibold tracking-wide transition-all ${
          notification.type === 'error' ? 'bg-rose-600 text-white' : 'bg-slate-900 text-white'
        }`}>
          {notification.msg}
        </div>
      )}

      {aiModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-2xl max-w-md w-full overflow-hidden border border-slate-200">
            <div className="p-4 border-b border-slate-200 flex justify-between items-center bg-slate-50">
              <div>
                <h4 className="font-bold text-sm text-slate-900">AI Engine Settings</h4>
                <p className="text-[11px] text-slate-500">Connect Google Gemini, Groq, or OpenAI — or use Built-in Semantic AI</p>
              </div>
              <button
                onClick={() => setAiModalOpen(false)}
                className="text-slate-400 hover:text-slate-800 font-bold text-sm px-2 py-1"
              >
                ✕
              </button>
            </div>
            <div className="p-5 space-y-3 text-xs">
              <div className="p-2.5 bg-indigo-50 border border-indigo-200 rounded-lg text-indigo-900">
                <strong>Active Mode:</strong> {aiStatus.engine_name}
              </div>
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Provider</label>
                <select
                  value={aiProvider}
                  onChange={(e) => setAiProvider(e.target.value)}
                  className="w-full border border-slate-300 rounded-lg px-3 py-2 text-xs"
                >
                  <option value="auto">Auto-Detect from Key (Recommended)</option>
                  <option value="gemini">Google Gemini 2.5 Flash (AIza...)</option>
                  <option value="groq">Groq Llama 3.3 70B (gsk_...)</option>
                  <option value="openai">OpenAI GPT-4o-mini (sk-...)</option>
                </select>
              </div>
              <div>
                <label className="block font-semibold text-slate-700 mb-1">API Key (Optional, stored in session only)</label>
                <input
                  type="password"
                  placeholder="Paste AIza... (Gemini), gsk_... (Groq), or sk-..."
                  value={aiApiKey}
                  onChange={(e) => setAiApiKey(e.target.value)}
                  className="w-full border border-slate-300 rounded-lg px-3 py-2 font-mono text-xs"
                />
              </div>
              <div className="flex gap-2 pt-2">
                <button
                  onClick={() => handleSaveAiConfig(false)}
                  disabled={aiLoading}
                  className="flex-1 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white font-semibold py-2 rounded-lg transition"
                >
                  {aiLoading ? 'Verifying...' : 'Save & Verify AI'}
                </button>
                <button
                  onClick={() => handleSaveAiConfig(true)}
                  disabled={aiLoading}
                  className="px-3 bg-slate-100 hover:bg-slate-200 text-slate-700 font-semibold py-2 rounded-lg transition"
                >
                  Use Built-in
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {specViewerContent && (
        <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-2xl max-w-2xl w-full max-h-[85vh] flex flex-col overflow-hidden">
            <div className="p-4 border-b border-slate-200 flex justify-between items-center bg-slate-50">
              <span className="font-bold text-xs text-slate-800">
                OpenAPI Contract Inspection (Version {specViewerContent.tag})
              </span>
              <button
                onClick={() => setSpecViewerContent(null)}
                className="text-slate-400 hover:text-slate-800 font-bold text-sm px-2 py-1"
              >
                ✕
              </button>
            </div>
            <pre className="p-4 bg-slate-900 text-slate-100 font-mono text-xs overflow-auto flex-1">
              {specViewerContent.spec}
            </pre>
          </div>
        </div>
      )}

      {/* Navbar */}
      <header className="bg-white border-b border-slate-200">
        <div className="max-w-7xl mx-auto px-6 py-3 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-8 h-8 rounded-lg bg-indigo-600 flex items-center justify-center text-white font-bold text-sm shadow-sm">
              AB
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="font-bold text-base text-slate-900 tracking-tight">APIBridge</span>
                <span className="text-[11px] font-medium bg-slate-100 text-slate-600 px-1.5 py-0.5 rounded border border-slate-200">
                  v2.0
                </span>
                <span className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-600 bg-emerald-50 px-2 py-0.5 rounded-full border border-emerald-200">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse"></span>
                  Dynamic Proxy Online
                </span>
              </div>
              <p className="text-[11px] text-slate-500">Breaking-Change Detection & Sandboxed Adapter Gateway</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <div className="flex items-center gap-2 bg-slate-50 border border-slate-300 rounded-lg px-3 py-1.5 shadow-sm text-xs">
              <span className="text-slate-500 font-medium">Active Service:</span>
              <select
                value={selectedApiId}
                onChange={(e) => setSelectedApiId(e.target.value)}
                className="bg-transparent font-semibold text-slate-800 focus:outline-none cursor-pointer"
              >
                {apis.length === 0 ? (
                  <option value="">No Services (Register in Tab 2)</option>
                ) : (
                  apis.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name} (ID: {a.id}){a.base_url ? ' • External' : ''}
                    </option>
                  ))
                )}
              </select>
            </div>

            <button
              onClick={() => setAiModalOpen(true)}
              className={`text-[11px] font-semibold px-2.5 py-1.5 rounded-lg border transition ${
                aiStatus.llm_configured
                  ? 'text-emerald-700 bg-emerald-50 hover:bg-emerald-100 border-emerald-200'
                  : 'text-indigo-700 bg-indigo-50 hover:bg-indigo-100 border-indigo-200'
              }`}
              title="Configure Live LLM (Gemini/Groq/OpenAI) or Built-in Semantic AI"
            >
              AI: {aiStatus.llm_configured ? aiStatus.engine_name : 'Semantic Engine'}
            </button>

            <button
              onClick={handleResetDatabase}
              className="text-[11px] font-semibold text-rose-700 bg-rose-50 hover:bg-rose-100 border border-rose-200 px-2.5 py-1.5 rounded-lg transition"
            >
              Reset to Blank
            </button>

            {apis.length === 0 && (
              <button
                onClick={handleSeedDatabase}
                className="text-[11px] font-semibold text-indigo-700 bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 px-2.5 py-1.5 rounded-lg transition"
              >
                Load Sample Services
              </button>
            )}

            <a
              href="/docs"
              target="_blank"
              rel="noreferrer"
              className="text-[11px] font-semibold text-slate-700 bg-slate-100 hover:bg-slate-200 border border-slate-300 px-2.5 py-1.5 rounded-lg transition"
            >
              Swagger API ↗
            </a>
          </div>
        </div>

        {/* 6 Navigation Tabs */}
        <div className="max-w-7xl mx-auto px-6 border-t border-slate-100 flex space-x-1 overflow-x-auto">
          {[
            { id: 'dashboard', label: '1. Overview' },
            { id: 'specs', label: '2. Contract Registry' },
            { id: 'diff', label: '3. Breaking Changes' },
            { id: 'adapters', label: '4. Adapter Studio' },
            { id: 'proxy', label: '5. Dynamic Proxy Gateway' },
            { id: 'tests', label: '6. Automated Tests' },
          ].map((tab) => (
            <button
              key={tab.id}
              onClick={() => setActiveTab(tab.id)}
              className={`py-3 px-3.5 text-xs font-medium border-b-2 transition-all whitespace-nowrap ${
                activeTab === tab.id
                  ? 'border-indigo-600 text-indigo-600 font-semibold bg-indigo-50/40'
                  : 'border-transparent text-slate-500 hover:text-slate-900 hover:border-slate-300'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </header>

      <main className="flex-1 max-w-7xl w-full mx-auto p-6 space-y-6">

        {/* TAB 1: OVERVIEW */}
        {activeTab === 'dashboard' && (
          <div className="space-y-6">
            <div className="bg-white border border-slate-200 rounded-xl p-6 shadow-sm flex flex-wrap items-center justify-between gap-4">
              <div>
                <h2 className="text-lg font-bold text-slate-900">API Contract & Compatibility Gateway</h2>
                <p className="text-xs text-slate-500 mt-1 max-w-2xl leading-relaxed">
                  Monitors OpenAPI 3.0 contracts ($ref schemas, requestBody, response schemas), detects breaking changes, synthesizes AST-sandboxed bidirectional adapters, and proxies live traffic to built-in mocks or external microservices.
                </p>
              </div>
              <button
                onClick={() => setActiveTab('proxy')}
                className="bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-4 py-2 rounded-lg shadow-sm transition"
              >
                Test Dynamic Proxy →
              </button>
            </div>

            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
              <div className="bg-white border border-slate-200 p-4 rounded-xl shadow-sm">
                <span className="text-xs font-medium text-slate-500">Registered APIs</span>
                <div className="text-2xl font-bold text-slate-900 mt-1">{stats.total_apis}</div>
                <span className="text-[11px] text-slate-400">{stats.total_versions} contracts stored</span>
              </div>
              <div className="bg-white border border-slate-200 p-4 rounded-xl shadow-sm">
                <span className="text-xs font-medium text-slate-500">Breaking Changes Flagged</span>
                <div className="text-2xl font-bold text-rose-600 mt-1">{stats.breaking_changes}</div>
                <span className="text-[11px] text-slate-400">{stats.total_changes} total diffs logged</span>
              </div>
              <div className="bg-white border border-slate-200 p-4 rounded-xl shadow-sm">
                <span className="text-xs font-medium text-slate-500">Active Adapters</span>
                <div className="text-2xl font-bold text-emerald-600 mt-1">{stats.total_adapters}</div>
                <span className="text-[11px] text-slate-400">AST-sandboxed runtime</span>
              </div>
              <div className="bg-white border border-slate-200 p-4 rounded-xl shadow-sm">
                <span className="text-xs font-medium text-slate-500">Test Pass Rate</span>
                <div className="text-2xl font-bold text-indigo-600 mt-1">{testSummary.pass_rate}%</div>
                <span className="text-[11px] text-slate-400">{testSummary.total_runs} validations logged</span>
              </div>
            </div>

            {/* Active Service Pipeline + Upstream Config */}
            <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
              <div className="flex flex-wrap justify-between items-center border-b border-slate-100 pb-3 gap-2">
                <div>
                  <h3 className="font-bold text-xs text-slate-900 uppercase tracking-wider">
                    Active Service Pipeline: <span className="text-indigo-600 font-semibold">{currentApi.name}</span>
                  </h3>
                  <span className="text-[11px] text-slate-500 font-mono">Service ID: #{selectedApiId || 'None'}</span>
                </div>
                {selectedApiId && (
                  <button
                    onClick={handleDeleteCurrentApi}
                    className="text-[11px] text-rose-600 hover:text-rose-800 border border-rose-200 bg-rose-50 px-2.5 py-1 rounded font-semibold"
                  >
                    Delete Service
                  </button>
                )}
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
                <div className="p-3 bg-slate-50 border border-slate-200 rounded-lg">
                  <span className="text-slate-500 font-medium block">Ingested Versions</span>
                  <div className="font-bold text-slate-800 text-sm mt-0.5">{versions.length} versions</div>
                  <span className="text-[11px] text-slate-500">{versions.map(v => `v${v.version_tag}`).join(', ') || 'No contracts uploaded yet'}</span>
                </div>
                <div className="p-3 bg-slate-50 border border-slate-200 rounded-lg">
                  <span className="text-slate-500 font-medium block">Runtime Adapter</span>
                  <div className="font-bold text-emerald-700 text-sm mt-0.5">
                    {activeApprovedAdapter ? `Adapter #${activeApprovedAdapter.id} Active` : 'No Approved Adapter'}
                  </div>
                  <span className="text-[11px] text-slate-500">
                    {activeApprovedAdapter ? `${activeApprovedAdapter.old_endpoint} → ${activeApprovedAdapter.new_endpoint}` : 'Pass-through mode'}
                  </span>
                </div>
                <div className="p-3 bg-slate-50 border border-slate-200 rounded-lg">
                  <span className="text-slate-500 font-medium block">Upstream Target</span>
                  <div className="font-mono font-bold text-indigo-700 text-xs mt-0.5 truncate">
                    {currentApi.base_url || `Built-in Dynamic Mock (/mock/${selectedApiId || '...'})`}
                  </div>
                  <span className="text-[11px] text-emerald-600 font-medium">
                    {currentApi.base_url ? '● External HTTP Forwarding' : '● Contract Mock Active'}
                  </span>
                </div>
              </div>

              {selectedApiId && (
                <form onSubmit={handleUpdateUpstreamUrl} className="pt-2 border-t border-slate-100 flex flex-wrap items-center gap-2 text-xs">
                  <label className="font-semibold text-slate-700">Upstream Base URL:</label>
                  <input
                    type="text"
                    value={editBaseUrl}
                    onChange={(e) => setEditBaseUrl(e.target.value)}
                    placeholder="Leave blank for Mock Engine, or enter http://localhost:9000"
                    className="flex-1 min-w-[240px] bg-white border border-slate-300 rounded-lg px-3 py-1.5 font-mono text-xs focus:outline-none focus:border-indigo-500"
                  />
                  <button type="submit" className="bg-slate-800 hover:bg-black text-white font-semibold px-3.5 py-1.5 rounded-lg transition">
                    Save Target URL
                  </button>
                </form>
              )}
            </div>
          </div>
        )}

        {/* TAB 2: CONTRACT REGISTRY */}
        {activeTab === 'specs' && (
          <div className="space-y-6">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
                <div>
                  <h3 className="font-bold text-sm text-slate-900">Register API Service</h3>
                  <p className="text-xs text-slate-500 mt-0.5">Register a microservice and optionally point to a real upstream server.</p>
                </div>

                <form onSubmit={handleRegisterApi} className="space-y-3">
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Service Name</label>
                    <input
                      type="text"
                      placeholder="e.g. Courier Tracking Service"
                      value={newApiName}
                      onChange={(e) => setNewApiName(e.target.value)}
                      className="w-full bg-white border border-slate-300 rounded-lg px-3 py-2 text-xs text-slate-800 focus:outline-none focus:border-indigo-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Description (Optional)</label>
                    <input
                      type="text"
                      placeholder="e.g. Shipment and package status microservice"
                      value={newApiDesc}
                      onChange={(e) => setNewApiDesc(e.target.value)}
                      className="w-full bg-white border border-slate-300 rounded-lg px-3 py-2 text-xs text-slate-800 focus:outline-none focus:border-indigo-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Upstream Base URL (Optional)</label>
                    <input
                      type="text"
                      placeholder="e.g. https://api.example.com (blank = built-in mock)"
                      value={newApiBaseUrl}
                      onChange={(e) => setNewApiBaseUrl(e.target.value)}
                      className="w-full bg-white border border-slate-300 rounded-lg px-3 py-2 text-xs font-mono text-slate-800 focus:outline-none focus:border-indigo-500"
                    />
                  </div>
                  <button
                    type="submit"
                    className="bg-slate-900 hover:bg-black text-white text-xs font-semibold px-4 py-2 rounded-lg transition"
                  >
                    Register Service
                  </button>
                </form>
              </div>

              <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="font-bold text-sm text-slate-900">
                      Upload Contract: <span className="text-indigo-600">{currentApi.name}</span>
                    </h3>
                    <p className="text-xs text-slate-500 mt-0.5">Upload .json/.yaml file or paste spec below.</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 text-xs">
                    <button type="button" onClick={() => fillSampleSpec('users', '1.0.0')} className="text-indigo-600 hover:underline text-[11px]">
                      Users v1
                    </button>
                    <span className="text-slate-300">|</span>
                    <button type="button" onClick={() => fillSampleSpec('users', '2.0.0')} className="text-indigo-600 hover:underline text-[11px]">
                      v2
                    </button>
                    <span className="text-slate-300">|</span>
                    <button type="button" onClick={() => fillSampleSpec('products', '1.0.0')} className="text-indigo-600 hover:underline text-[11px]">
                      Products v1
                    </button>
                    <span className="text-slate-300">|</span>
                    <button type="button" onClick={() => fillSampleSpec('products', '2.0.0')} className="text-indigo-600 hover:underline text-[11px]">
                      v2
                    </button>
                    <span className="text-slate-300">|</span>
                    <button type="button" onClick={() => fillSampleSpec('hospital', '1.0.0')} className="text-indigo-600 hover:underline text-[11px]">
                      Hospital v1
                    </button>
                    <span className="text-slate-300">|</span>
                    <button type="button" onClick={() => fillSampleSpec('hospital', '2.0.0')} className="text-indigo-600 hover:underline text-[11px]">
                      v2
                    </button>
                    <span className="text-slate-300">|</span>
                    <button
                      type="button"
                      onClick={handleAiGenerateSpecsOnly}
                      disabled={aiLoading || !selectedApiId}
                      className="text-[11px] font-semibold text-indigo-700 bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 px-2 py-0.5 rounded transition disabled:opacity-50"
                    >
                      {aiLoading ? 'Generating...' : 'AI Generate v1 & v2'}
                    </button>
                  </div>
                </div>

                {uploadFeedback && (
                  <div className={`p-3 rounded-lg border text-xs font-medium ${
                    uploadFeedback.type === 'error'
                      ? 'bg-rose-50 border-rose-300 text-rose-800'
                      : 'bg-emerald-50 border-emerald-300 text-emerald-800'
                  }`}>
                    {uploadFeedback.msg}
                  </div>
                )}

                <form onSubmit={handleUploadSpec} className="space-y-3">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1">Version Tag</label>
                      <input
                        type="text"
                        placeholder="e.g. 1.0.0 or 2.0.0"
                        value={uploadVersionTag}
                        onChange={(e) => setUploadVersionTag(e.target.value)}
                        className="w-full bg-white border border-slate-300 rounded-lg px-3 py-2 text-xs text-slate-800 focus:outline-none focus:border-indigo-500"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1">Or Choose .json / .yaml File</label>
                      <input
                        ref={fileInputRef}
                        type="file"
                        accept=".json,.yaml,.yml"
                        onChange={(e) => {
                          const f = e.target.files?.[0] || null;
                          setUploadFile(f);
                          if (f) setUploadFeedback(null);
                        }}
                        className="w-full text-[11px] text-slate-600 file:mr-2 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-semibold file:bg-indigo-50 file:text-indigo-700 hover:file:bg-indigo-100"
                      />
                    </div>
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Contract Content (JSON or YAML)</label>
                    <textarea
                      rows={4}
                      placeholder='{"openapi": "3.0.0", "paths": { ... }}'
                      value={uploadSpecContent}
                      onChange={(e) => {
                        setUploadSpecContent(e.target.value);
                        if (uploadFile) {
                          setUploadFile(null);
                          if (fileInputRef.current) fileInputRef.current.value = '';
                        }
                      }}
                      className="w-full bg-slate-50 border border-slate-300 rounded-lg p-2.5 text-xs font-mono text-slate-800 focus:outline-none focus:border-indigo-500"
                    ></textarea>
                  </div>
                  <button
                    type="submit"
                    disabled={uploading}
                    className="bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white text-xs font-semibold px-4 py-2 rounded-lg transition"
                  >
                    {uploading ? 'Uploading Contract...' : 'Save & Ingest Contract'}
                  </button>
                </form>
              </div>
            </div>

            <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3">
              <h3 className="font-bold text-sm text-slate-900">
                Ingested Versions for: <span className="text-indigo-600">{currentApi.name}</span>
              </h3>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-200 text-slate-500 bg-slate-50">
                      <th className="py-2.5 px-3 font-semibold">ID</th>
                      <th className="py-2.5 px-3 font-semibold">Version Tag</th>
                      <th className="py-2.5 px-3 font-semibold">Ingestion Timestamp</th>
                      <th className="py-2.5 px-3 font-semibold text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {versions.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="py-4 text-center text-slate-400">
                          No contracts uploaded for this service yet. Use the upload form above.
                        </td>
                      </tr>
                    ) : (
                      versions.map((v) => (
                        <tr key={v.id} className="hover:bg-slate-50/50">
                          <td className="py-2.5 px-3 font-mono text-slate-500">#{v.id}</td>
                          <td className="py-2.5 px-3 font-bold text-slate-800">Version {v.version_tag}</td>
                          <td className="py-2.5 px-3 text-slate-500">{v.created_at}</td>
                          <td className="py-2.5 px-3 text-right">
                            <button
                              onClick={() => handleInspectSpec(v.id, v.version_tag)}
                              className="text-indigo-600 hover:text-indigo-800 font-semibold bg-indigo-50 border border-indigo-200 px-2.5 py-1 rounded text-[11px] transition"
                            >
                              Inspect Raw Spec
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {/* TAB 3: BREAKING CHANGES */}
        {activeTab === 'diff' && (
          <div className="space-y-6">
            <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
              <div>
                <h3 className="font-bold text-sm text-slate-900">
                  AST Diff & Classification Engine (<span className="text-indigo-600">{currentApi.name}</span>)
                </h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  Resolves $ref pointers and analyzes paths, methods, parameters, request bodies, and response schemas.
                </p>
              </div>

              <div className="flex flex-wrap items-end gap-4">
                <div className="w-52">
                  <label className="block text-xs font-semibold text-slate-700 mb-1">Old Version (Base)</label>
                  <select
                    value={diffOldVer}
                    onChange={(e) => setDiffOldVer(e.target.value)}
                    className="w-full bg-white border border-slate-300 rounded-lg px-3 py-2 text-xs text-slate-800"
                  >
                    {versions.map((v) => (
                      <option key={v.id} value={v.id}>
                        v{v.version_tag} (ID: {v.id})
                      </option>
                    ))}
                  </select>
                </div>

                <div className="w-52">
                  <label className="block text-xs font-semibold text-slate-700 mb-1">New Version (Target)</label>
                  <select
                    value={diffNewVer}
                    onChange={(e) => setDiffNewVer(e.target.value)}
                    className="w-full bg-white border border-slate-300 rounded-lg px-3 py-2 text-xs text-slate-800"
                  >
                    {versions.map((v) => (
                      <option key={v.id} value={v.id}>
                        v{v.version_tag} (ID: {v.id})
                      </option>
                    ))}
                  </select>
                </div>

                <button
                  onClick={handleRunDiff}
                  disabled={loading || versions.length < 2}
                  className="bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white text-xs font-semibold px-5 py-2.5 rounded-lg transition"
                >
                  {loading ? 'Analyzing Contracts...' : 'Compare Contracts'}
                </button>

                <button
                  onClick={handleAnalyzeWithAi}
                  disabled={aiLoading || versions.length < 2}
                  className="bg-slate-900 hover:bg-black disabled:opacity-50 text-white text-xs font-semibold px-4 py-2.5 rounded-lg transition"
                >
                  {aiLoading ? 'AI Thinking...' : 'AI Migration Analysis'}
                </button>
              </div>
              {versions.length < 2 && (
                <p className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2">
                  Currently {versions.length} version(s) uploaded for {currentApi.name}. Upload both Version 1.0.0 and Version 2.0.0 in Tab 2 to compare.
                </p>
              )}
            </div>

            {aiAnalysis && (
              <div className="bg-indigo-50/60 border border-indigo-200 rounded-xl p-5 shadow-sm space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-bold text-sm text-indigo-950">AI Migration Impact Summary</span>
                    <span className="text-[11px] font-semibold bg-white text-indigo-700 border border-indigo-200 px-2 py-0.5 rounded-md">
                      {aiAnalysis.engine}
                    </span>
                  </div>
                  <span className={`text-[11px] font-bold px-2.5 py-0.5 rounded uppercase ${
                    aiAnalysis.risk_level === 'HIGH'
                      ? 'bg-rose-600 text-white'
                      : aiAnalysis.risk_level === 'MEDIUM'
                      ? 'bg-amber-500 text-white'
                      : 'bg-emerald-600 text-white'
                  }`}>
                    Risk: {aiAnalysis.risk_level}
                  </span>
                </div>
                <p className="text-xs text-slate-700 leading-relaxed">{aiAnalysis.summary}</p>
                {aiAnalysis.recommended_adapters?.map((rec, idx) => (
                  <div key={idx} className="bg-white border border-indigo-200 rounded-lg p-3 flex flex-wrap items-center justify-between gap-3 text-xs">
                    <div>
                      <div className="font-mono font-bold text-slate-800">
                        {rec.method} {rec.old_endpoint} → {rec.new_endpoint}
                        <span className="ml-2 text-indigo-600">({rec.confidence_percent}% confidence)</span>
                      </div>
                      <div className="text-slate-500 mt-0.5">{rec.reason}</div>
                    </div>
                    <button
                      onClick={() => handleGenerateAdapterDynamic(rec.old_endpoint, rec.new_endpoint, rec.method, rec.field_mappings)}
                      className="bg-indigo-600 hover:bg-indigo-700 text-white font-semibold px-3 py-1.5 rounded-lg transition"
                    >
                      Synthesize AI Fix →
                    </button>
                  </div>
                ))}
              </div>
            )}

            {diffResult && (
              <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
                <div className="flex flex-wrap items-center justify-between pb-3 border-b border-slate-200 gap-2">
                  <h4 className="font-bold text-sm text-slate-800">
                    Analysis Report: v{diffResult.old_version_tag} → v{diffResult.new_version_tag}
                  </h4>
                  <div className="flex gap-2 text-xs">
                    <span className="bg-rose-50 text-rose-700 border border-rose-200 px-2 py-0.5 rounded-md font-bold">
                      {diffResult.summary.breaking} Breaking
                    </span>
                    <span className="bg-emerald-50 text-emerald-700 border border-emerald-200 px-2 py-0.5 rounded-md font-semibold">
                      {diffResult.summary.non_breaking} Non-Breaking
                    </span>
                    <span className="bg-sky-50 text-sky-700 border border-sky-200 px-2 py-0.5 rounded-md font-semibold">
                      {diffResult.summary.cosmetic} Cosmetic
                    </span>
                  </div>
                </div>

                <div className="space-y-3">
                  {diffResult.changes.map((item, i) => {
                    const isBreaking = item.severity === 'BREAKING';
                    const isCosmetic = item.severity === 'COSMETIC';
                    const det = item.details || {};
                    const renameEndpointDiff = diffResult.changes.find(c => c.change_type === 'ENDPOINT_RENAMED');
                    const targetEp = det.new_endpoint || renameEndpointDiff?.details?.new_endpoint || item.endpoint;

                    return (
                      <div
                        key={i}
                        className={`p-4 rounded-lg border text-xs flex flex-wrap items-start justify-between gap-3 ${
                          isBreaking
                            ? 'bg-rose-50/40 border-rose-200'
                            : isCosmetic
                            ? 'bg-sky-50/40 border-sky-200'
                            : 'bg-emerald-50/40 border-emerald-200'
                        }`}
                      >
                        <div>
                          <div className="flex items-center gap-2">
                            <span
                              className={`text-[10px] font-bold px-2 py-0.5 rounded uppercase ${
                                isBreaking
                                  ? 'bg-rose-600 text-white'
                                  : isCosmetic
                                  ? 'bg-sky-600 text-white'
                                  : 'bg-emerald-600 text-white'
                              }`}
                            >
                              {item.severity}
                            </span>
                            <span className="font-mono font-bold text-slate-800">{item.change_type}</span>
                            <span className="font-mono text-slate-500">
                              {item.method} {item.endpoint}
                            </span>
                          </div>
                          <p className="text-slate-700 mt-2 leading-relaxed">{item.description}</p>
                          {det.old_field && det.new_field && (
                            <span className="inline-block mt-1 font-mono text-[11px] text-indigo-700 bg-indigo-50 px-2 py-0.5 rounded border border-indigo-200">
                              {det.location === 'request' ? 'Request' : 'Response'} rename: <code>{det.old_field}</code> → <code>{det.new_field}</code>
                            </span>
                          )}
                        </div>

                        {isBreaking && (
                          <button
                            onClick={() => {
                              const inferredMethod =
                                item.method === 'ANY' || item.method === 'ALL'
                                  ? diffResult.changes.find(c => !['ANY', 'ALL'].includes(c.method))?.method || 'GET'
                                  : item.method;
                              handleGenerateAdapterDynamic(item.endpoint, targetEp, inferredMethod);
                            }}
                            className="bg-slate-900 hover:bg-black text-white text-xs px-3.5 py-1.5 rounded-lg font-medium transition"
                          >
                            Synthesize Adapter →
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 4: ADAPTER STUDIO */}
        {activeTab === 'adapters' && (
          <div className="space-y-6">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
              <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-sm space-y-4">
                <div className="flex justify-between items-center">
                  <h3 className="font-bold text-sm text-slate-800">Generated Adapters</h3>
                  <span className="text-[11px] text-slate-500">Service #{selectedApiId}</span>
                </div>

                <div className="space-y-2">
                  {adapters.filter(a => a.api_id.toString() === selectedApiId?.toString()).length === 0 ? (
                    <p className="text-xs text-slate-400 py-4 text-center">
                      No adapters yet. Run diff in Tab 3 or synthesize a custom adapter below.
                    </p>
                  ) : (
                    adapters.filter(a => a.api_id.toString() === selectedApiId?.toString()).map((a) => (
                      <div
                        key={a.id}
                        onClick={() => setSelectedAdapter(a)}
                        className={`p-3 rounded-lg border text-xs cursor-pointer transition ${
                          selectedAdapter?.id === a.id
                            ? 'bg-indigo-50 border-indigo-500 text-indigo-950 font-medium'
                            : 'bg-white border-slate-200 hover:bg-slate-50 text-slate-700'
                        }`}
                      >
                        <div className="flex justify-between items-center mb-1">
                          <span className="font-bold">Adapter #{a.id} ({a.method})</span>
                          <span
                            className={`text-[10px] font-bold px-1.5 py-0.5 rounded ${
                              a.status === 'APPROVED'
                                ? 'bg-emerald-100 text-emerald-800'
                                : a.status === 'REJECTED'
                                ? 'bg-rose-100 text-rose-800'
                                : 'bg-amber-100 text-amber-800'
                            }`}
                          >
                            {a.status}
                          </span>
                        </div>
                        <div className="font-mono text-[11px] text-slate-500">
                          {a.old_endpoint} → {a.new_endpoint}
                        </div>
                      </div>
                    ))
                  )}
                </div>

                {/* Custom Adapter Synthesizer */}
                <div className="pt-4 border-t border-slate-200 space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-xs text-slate-800">Custom Adapter Synthesizer</span>
                    <button
                      type="button"
                      onClick={handleSuggestMapping}
                      disabled={aiLoading}
                      className="text-[11px] font-semibold bg-indigo-50 hover:bg-indigo-100 text-indigo-700 border border-indigo-200 px-2 py-0.5 rounded transition"
                    >
                      {aiLoading ? 'Scanning...' : 'AI Auto-Detect'}
                    </button>
                  </div>
                  {aiSuggestInfo && (
                    <div className="p-2 bg-indigo-50/70 border border-indigo-200 rounded text-[11px] text-indigo-900">
                      <strong>{aiSuggestInfo.engine}</strong> ({aiSuggestInfo.confidence_percent}% match): {aiSuggestInfo.reason}
                    </div>
                  )}
                  <div className="space-y-2 text-xs">
                    <div className="flex gap-2">
                      <select
                        value={customMethod}
                        onChange={(e) => setCustomMethod(e.target.value)}
                        className="border border-slate-300 rounded px-2 py-1.5 font-bold text-[11px]"
                      >
                        <option value="GET">GET</option>
                        <option value="POST">POST</option>
                        <option value="PUT">PUT</option>
                        <option value="DELETE">DELETE</option>
                      </select>
                      <input
                        type="text"
                        placeholder="Old path (/v1/orders)"
                        value={customOldEp}
                        onChange={(e) => setCustomOldEp(e.target.value)}
                        className="w-full border border-slate-300 rounded px-2.5 py-1.5 font-mono text-[11px]"
                      />
                    </div>
                    <input
                      type="text"
                      placeholder="New path (/v2/orders)"
                      value={customNewEp}
                      onChange={(e) => setCustomNewEp(e.target.value)}
                      className="w-full border border-slate-300 rounded px-2.5 py-1.5 font-mono text-[11px]"
                    />
                    <input
                      type="text"
                      placeholder="Response field map (new_key:old_key, ...)"
                      value={customMappingsStr}
                      onChange={(e) => setCustomMappingsStr(e.target.value)}
                      className="w-full border border-slate-300 rounded px-2.5 py-1.5 font-mono text-[11px]"
                    />
                    <button
                      type="button"
                      onClick={() => {
                        if (!customOldEp.trim() || !customNewEp.trim()) {
                          notify('Enter old and new paths', 'error');
                          return;
                        }
                        let mappings = null;
                        if (customMappingsStr.includes(':')) {
                          mappings = {};
                          customMappingsStr.split(',').forEach(pair => {
                            const [k, v] = pair.split(':').map(s => s.trim());
                            if (k && v) mappings[k] = v;
                          });
                        }
                        handleGenerateAdapterDynamic(customOldEp.trim(), customNewEp.trim(), customMethod, mappings);
                        setCustomOldEp('');
                        setCustomNewEp('');
                        setCustomMappingsStr('');
                      }}
                      className="w-full bg-slate-900 hover:bg-black text-white font-semibold py-1.5 rounded transition text-xs"
                    >
                      Synthesize Custom Adapter
                    </button>
                  </div>
                </div>
              </div>

              {/* Editable Code Viewer & HITL Approval */}
              <div className="md:col-span-2 bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
                {selectedAdapter ? (
                  <div>
                    <div className="flex flex-wrap items-center justify-between pb-3 border-b border-slate-200 gap-2 mb-3">
                      <div>
                        <h4 className="font-bold text-sm text-slate-900">
                          Python Transformation Module (Adapter #{selectedAdapter.id})
                        </h4>
                        <span className="text-xs text-slate-500 font-mono">
                          Route mapping: <code>{selectedAdapter.old_endpoint}</code> → <code>{selectedAdapter.new_endpoint}</code>
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          onClick={handleSaveAdapterCode}
                          className="bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-3 py-1.5 rounded-lg transition"
                        >
                          Save Code (AST Check)
                        </button>

                        {selectedAdapter.status !== 'APPROVED' && (
                          <button
                            onClick={() => handleApproveAdapter(selectedAdapter.id)}
                            className="bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold px-3 py-1.5 rounded-lg transition"
                          >
                            Approve for Proxy
                          </button>
                        )}
                        {selectedAdapter.status === 'APPROVED' && (
                          <button
                            onClick={() => handleRejectAdapter(selectedAdapter.id)}
                            className="bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold px-3 py-1.5 rounded-lg transition"
                          >
                            Reject / Deactivate
                          </button>
                        )}
                      </div>
                    </div>

                    <textarea
                      rows={15}
                      value={editedAdapterCode}
                      onChange={(e) => setEditedAdapterCode(e.target.value)}
                      spellCheck={false}
                      className="w-full bg-slate-900 text-emerald-100 p-4 rounded-lg font-mono text-xs leading-relaxed focus:outline-none focus:ring-2 focus:ring-indigo-500 shadow-inner"
                    />

                    <div className="p-3 bg-slate-50 border border-slate-200 rounded-lg text-xs text-slate-700 mt-3 flex flex-wrap justify-between gap-2">
                      <span>
                        <strong>Execution Logic:</strong> {selectedAdapter.explanation}
                      </span>
                      <span className="font-semibold text-slate-600">
                        Status: {selectedAdapter.status}
                      </span>
                    </div>
                  </div>
                ) : (
                  <p className="text-xs text-slate-400 py-12 text-center">
                    Select an adapter from the list to edit or approve transformation code.
                  </p>
                )}
              </div>
            </div>
          </div>
        )}

        {/* TAB 5: DYNAMIC PROXY GATEWAY */}
        {activeTab === 'proxy' && (
          <div className="space-y-6 max-w-5xl mx-auto">
            <div className="bg-white border border-slate-200 rounded-xl p-6 shadow-sm space-y-5">
              <div className="flex flex-wrap justify-between items-start gap-2">
                <div>
                  <h3 className="font-bold text-base text-slate-900">
                    Dynamic Reverse Proxy Gateway (Live Execution)
                  </h3>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Forwards legacy calls through your AST-validated adapter to either the contract mock engine or your external microservice URL.
                  </p>
                </div>
                <span className="text-[11px] font-mono bg-slate-100 border border-slate-200 px-2.5 py-1 rounded text-slate-700">
                  Mode: {currentApi.base_url ? `External (${currentApi.base_url})` : 'Built-in Contract Mock'}
                </span>
              </div>

              {activeApprovedAdapter ? (
                <div className="p-3.5 bg-emerald-50 border border-emerald-200 rounded-lg text-xs text-emerald-900 flex items-center justify-between">
                  <span>
                    ✓ <strong>Active Adapter Deployed:</strong> Adapter #{activeApprovedAdapter.id} (<code>{activeApprovedAdapter.old_endpoint}</code> → <code>{activeApprovedAdapter.new_endpoint}</code>) is routing traffic live.
                  </span>
                  <span className="font-bold bg-emerald-600 text-white text-[10px] px-2 py-0.5 rounded">ONLINE</span>
                </div>
              ) : (
                <div className="p-3.5 bg-amber-50 border border-amber-200 rounded-lg text-xs text-amber-900 flex items-center justify-between">
                  <span>
                    ⚠️ No Approved Adapter Active for this service. Legacy requests fall through directly to upstream.
                  </span>
                  {anyAdapterForSelected && (
                    <button
                      onClick={() => handleApproveAdapter(anyAdapterForSelected.id)}
                      className="bg-emerald-600 hover:bg-emerald-700 text-white font-semibold px-2.5 py-1 rounded text-xs transition"
                    >
                      Approve Adapter #{anyAdapterForSelected.id}
                    </button>
                  )}
                </div>
              )}

              <div className="space-y-3">
                <div className="p-2.5 bg-slate-100 border border-slate-300 rounded-lg flex flex-wrap items-center gap-2">
                  <select
                    value={proxyMethod}
                    onChange={(e) => setProxyMethod(e.target.value)}
                    className="bg-slate-800 text-white text-xs font-bold px-2 py-1.5 rounded focus:outline-none cursor-pointer"
                  >
                    <option value="GET">GET</option>
                    <option value="POST">POST</option>
                    <option value="PUT">PUT</option>
                    <option value="PATCH">PATCH</option>
                    <option value="DELETE">DELETE</option>
                  </select>

                  <span className="text-xs font-mono text-slate-500 select-none">Target Path:</span>

                  <input
                    type="text"
                    value={proxyPath}
                    onChange={(e) => setProxyPath(e.target.value)}
                    className="bg-white border border-slate-300 rounded px-2.5 py-1.5 text-xs font-mono text-slate-800 focus:outline-none focus:border-indigo-500 flex-1 min-w-[140px]"
                    placeholder="/users, /products, /accounts, etc."
                  />
                </div>

                {['POST', 'PUT', 'PATCH'].includes(proxyMethod) && (
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">JSON Request Body Payload</label>
                    <textarea
                      rows={3}
                      value={proxyBody}
                      onChange={(e) => setProxyBody(e.target.value)}
                      placeholder='{"name": "Puru", "email": "puru@example.com"}'
                      className="w-full bg-slate-50 border border-slate-300 rounded-lg p-2.5 text-xs font-mono text-slate-800 focus:outline-none focus:border-indigo-500"
                    />
                  </div>
                )}
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-1">
                <button
                  onClick={handleTestDirectUpstream}
                  disabled={directLoading}
                  className="bg-rose-700 hover:bg-rose-800 text-white text-xs font-bold py-3 px-4 rounded-lg shadow-sm transition flex items-center justify-center gap-2"
                >
                  <span className="w-2 h-2 rounded-full bg-rose-300 animate-ping"></span>
                  {directLoading ? 'Testing Direct Upstream...' : '1. Test Without Proxy (Upstream Direct)'}
                </button>

                <button
                  onClick={handleTestProxy}
                  disabled={proxyLoading}
                  className="bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold py-3 px-4 rounded-lg shadow-sm transition flex items-center justify-center gap-2"
                >
                  <span className="w-2 h-2 rounded-full bg-white animate-pulse"></span>
                  {proxyLoading ? 'Executing Dynamic Proxy...' : '2. Test With APIBridge Proxy (Healed)'}
                </button>
              </div>

              {(directResponse || proxyResponse) && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-5 pt-3">
                  <div className="border border-slate-200 rounded-xl p-4 bg-slate-50/70 space-y-3">
                    <div className="flex justify-between items-center pb-2 border-b border-slate-200">
                      <div>
                        <span className="font-bold text-xs text-rose-900 block">Without Proxy (Upstream Direct)</span>
                        <code className="text-[11px] text-slate-500 font-mono">{directResponse?.url || 'Awaiting test...'}</code>
                      </div>
                      {directResponse && (
                        <div className="text-right">
                          <span className={`text-xs font-bold px-2 py-0.5 rounded text-white ${
                            directResponse.status < 400 ? 'bg-emerald-600' : 'bg-rose-600'
                          }`}>
                            HTTP {directResponse.status}
                          </span>
                          <span className="text-[10px] text-slate-400 block mt-0.5">{directResponse.latencyMs}ms</span>
                        </div>
                      )}
                    </div>

                    {directResponse ? (
                      <div className="space-y-2">
                        <div className="bg-slate-900 text-slate-100 p-3 rounded-lg font-mono text-xs max-h-[220px] overflow-auto shadow-inner">
                          <pre>{typeof directResponse.body === 'string' ? directResponse.body : JSON.stringify(directResponse.body, null, 2)}</pre>
                        </div>
                        {directResponse.status === 404 && (
                          <div className="p-2.5 bg-rose-100/70 border border-rose-300 rounded text-[11px] text-rose-900 leading-relaxed">
                            💥 <strong>Consumer Outage:</strong> Legacy client calling <code>{proxyPath}</code> failed with 404 because this route was removed or renamed.
                          </div>
                        )}
                      </div>
                    ) : (
                      <p className="text-xs text-slate-400 py-10 text-center">Click '1. Test Without Proxy' to simulate upstream behavior.</p>
                    )}
                  </div>

                  <div className="border border-emerald-200 rounded-xl p-4 bg-emerald-50/20 space-y-3">
                    <div className="flex justify-between items-center pb-2 border-b border-emerald-100">
                      <div>
                        <span className="font-bold text-xs text-emerald-950 block">With APIBridge Dynamic Proxy</span>
                        <code className="text-[11px] text-slate-500 font-mono">{proxyResponse?.url || 'Awaiting test...'}</code>
                      </div>
                      {proxyResponse && (
                        <div className="text-right">
                          <span className={`text-xs font-bold px-2 py-0.5 rounded text-white ${
                            proxyResponse.status < 400 ? 'bg-emerald-600' : 'bg-rose-600'
                          }`}>
                            HTTP {proxyResponse.status}
                          </span>
                          <span className="text-[10px] text-slate-400 block mt-0.5">{proxyResponse.latencyMs}ms</span>
                        </div>
                      )}
                    </div>

                    {proxyResponse ? (
                      <div className="space-y-2">
                        <div className="bg-slate-900 text-slate-100 p-3 rounded-lg font-mono text-xs max-h-[220px] overflow-auto shadow-inner">
                          <pre>{typeof proxyResponse.body === 'string' ? proxyResponse.body : JSON.stringify(proxyResponse.body, null, 2)}</pre>
                        </div>
                        {proxyResponse.headers?.proxied === 'true' && proxyResponse.status < 400 && (
                          <div className="p-2.5 bg-emerald-100 border border-emerald-300 rounded text-[11px] text-emerald-900 leading-relaxed">
                            ✓ <strong>Zero-Downtime Restored ({proxyResponse.headers.upstreamMode}):</strong> Proxy intercepted <code>{proxyResponse.headers.originalPath}</code>, routed to <code>{proxyResponse.headers.targetPath}</code> in memory, and reconstructed expected fields.
                          </div>
                        )}
                        {proxyResponse.headers?.proxied === 'true' && proxyResponse.status >= 400 && (
                          <div className="p-2.5 bg-amber-100 border border-amber-300 rounded text-[11px] text-amber-950 leading-relaxed">
                            ⚠️ <strong>Route Target Mismatch (HTTP {proxyResponse.status}):</strong> Proxy rewrote <code>{proxyResponse.headers.originalPath}</code> → <code>{proxyResponse.headers.targetPath}</code>, but <code>{proxyResponse.headers.targetPath}</code> was not found on upstream. Use the exact path from your uploaded latest OpenAPI spec.
                          </div>
                        )}
                      </div>
                    ) : (
                      <p className="text-xs text-slate-400 py-10 text-center">Click '2. Test With APIBridge Proxy' to verify autonomous recovery.</p>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {/* TAB 6: AUTOMATED TESTS */}
        {activeTab === 'tests' && (
          <div className="space-y-6">
            <div className="bg-white border border-slate-200 rounded-xl p-6 shadow-sm space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h3 className="font-bold text-sm text-slate-900">
                    Automated Regression Testing — <span className="text-indigo-600">{currentApi.name}</span>
                  </h3>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Validates contract diffing, severity classification, AST security sandbox compilation, routing rewrite, and payload reconstruction on the active service.
                  </p>
                </div>
                <button
                  onClick={handleTriggerTests}
                  disabled={loading}
                  className="bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-4 py-2 rounded-lg transition"
                >
                  {loading ? 'Running Tests...' : 'Run Suite on Active Service'}
                </button>
              </div>

              <div className="divide-y divide-slate-100">
                {testRuns.length === 0 ? (
                  <p className="text-xs text-slate-400 py-6 text-center">No test runs recorded. Click 'Run Suite on Active Service' to execute.</p>
                ) : (
                  testRuns.map((t) => (
                    <div key={t.id} className="py-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div>
                        <span className="font-bold text-slate-800">{t.test_name}</span>
                        <p className="text-slate-500 text-[11px] mt-0.5">{t.details}</p>
                      </div>
                      <div className="text-right">
                        <span className={`px-2 py-0.5 rounded font-bold text-[10px] border ${
                          t.status === 'PASSED'
                            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                            : 'bg-rose-50 text-rose-700 border-rose-200'
                        }`}>
                          {t.status}
                        </span>
                        <span className="text-[10px] text-slate-400 block mt-0.5 font-mono">{t.executed_at}</span>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        )}
      </main>

      <footer className="bg-white border-t border-slate-200 py-3.5 text-center text-xs text-slate-500">
        APIBridge AI • Autonomous Breaking-Change Detection & Sandboxed Adapter Proxy
      </footer>
    </div>
  );
}
