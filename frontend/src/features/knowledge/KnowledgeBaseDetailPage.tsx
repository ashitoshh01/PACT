import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  FileUp,
  FlaskConical,
  Layers,
  Pause,
  Play,
  Plug,
  Plus,
  RefreshCw,
  Search,
  Settings,
  ShieldAlert,
  Sparkles,
  Trash2,
  Users,
} from 'lucide-react'
import { useAuth } from '@/contexts/AuthContext'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/utils'
import type {
  AccessibleResource,
  HitTestingResponse,
  IndexingEstimateResponse,
  KBDocument,
  KBMetadataField,
  KBQueryLog,
  KBSegment,
  KnowledgeBase,
  RetrievalSettingsConfig,
} from '@/types'
import {
  Button,
  Card,
  CardHeader,
  EmptyState,
  SensitivityBadge,
  StatusPill,
} from '@/components/ui/primitives'

type TabKey = 'documents' | 'segments' | 'hit_testing' | 'settings'

export function KnowledgeBaseDetailPage() {
  const { kbId } = useParams<{ kbId: string }>()
  const { lastWorkspaceEvent } = useAuth()
  const [kb, setKb] = useState<KnowledgeBase | null>(null)
  const [documents, setDocuments] = useState<KBDocument[]>([])
  const [queries, setQueries] = useState<KBQueryLog[]>([])
  const [metadataFields, setMetadataFields] = useState<KBMetadataField[]>([])
  const [activeTab, setActiveTab] = useState<TabKey>('documents')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  // Upload & Estimate state
  const [selectedFiles, setSelectedFiles] = useState<File[]>([])
  const [uploadForm, setUploadForm] = useState<'text_model' | 'hierarchical_model' | 'qa_model'>('text_model')
  const [uploadSensitivity, setUploadSensitivity] = useState<string>('internal')
  const [uploadMode, setUploadMode] = useState<'automatic' | 'custom'>('automatic')
  const [separator, setSeparator] = useState('\\n\\n')
  const [maxTokens, setMaxTokens] = useState(1024)
  const [chunkOverlap, setChunkOverlap] = useState(50)
  const [runSyncUpload, setRunSyncUpload] = useState(true)
  const [uploading, setUploading] = useState(false)
  const [estimating, setEstimating] = useState(false)
  const [estimate, setEstimate] = useState<IndexingEstimateResponse | null>(null)

  // Google Sync Modal
  const [showGoogleModal, setShowGoogleModal] = useState(false)
  const [googleResources, setGoogleResources] = useState<AccessibleResource[]>([])
  const [selectedGoogleIds, setSelectedGoogleIds] = useState<Record<string, boolean>>({})
  const [gmailThreadId, setGmailThreadId] = useState('')
  const [gmailSubject, setGmailSubject] = useState('')
  const [syncingGoogle, setSyncingGoogle] = useState(false)

  // Segments Inspector state
  const [selectedDocId, setSelectedDocId] = useState<string>('')
  const [segments, setSegments] = useState<KBSegment[]>([])
  const [segmentQuery, setSegmentQuery] = useState('')
  const [newSegContent, setNewSegContent] = useState('')
  const [newSegAnswer, setNewSegAnswer] = useState('')
  const [newChildBySeg, setNewChildBySeg] = useState<Record<string, string>>({})

  // Hit-Testing state
  const [hitQuery, setHitQuery] = useState('')
  const [hitSearchMethod, setHitSearchMethod] = useState<RetrievalSettingsConfig['search_method']>('hybrid_search')
  const [hitTopK, setHitTopK] = useState(6)
  const [hitReorder, setHitReorder] = useState(true)
  const [hitMetaMode, setHitMetaMode] = useState<'disabled' | 'manual' | 'automatic'>('automatic')
  const [hitFilterField, setHitFilterField] = useState('')
  const [hitFilterOp, setHitFilterOp] = useState('is')
  const [hitFilterVal, setHitFilterVal] = useState('')
  const [hitTesting, setHitTesting] = useState(false)
  const [hitResult, setHitResult] = useState<HitTestingResponse | null>(null)

  // Settings & Metadata Schema state
  const [editRetrieval, setEditRetrieval] = useState<RetrievalSettingsConfig | null>(null)
  const [editSummaryEnable, setEditSummaryEnable] = useState(false)
  const [editSummaryPrompt, setEditSummaryPrompt] = useState('')
  const [newFieldName, setNewFieldName] = useState('')
  const [newFieldType, setNewFieldType] = useState<'string' | 'number' | 'time'>('string')
  const [savingSettings, setSavingSettings] = useState(false)

  const loadAll = async () => {
    if (!kbId) return
    setLoading(true)
    setError(null)
    try {
      const [kbData, docsData, fieldsData, queryData] = await Promise.all([
        api.getKnowledgeBase(kbId),
        api.listKBDocuments(kbId),
        api.listKBMetadataFields(kbId),
        api.listKBQueries(kbId),
      ])
      setKb(kbData)
      setDocuments(docsData)
      setMetadataFields(fieldsData)
      setQueries(queryData)
      setUploadForm(kbData.chunk_structure)
      setUploadSensitivity(kbData.default_sensitivity)
      setEditRetrieval(kbData.retrieval_model)
      setEditSummaryEnable(Boolean(kbData.summary_index_setting?.enable))
      setEditSummaryPrompt(String(kbData.summary_index_setting?.summary_prompt || ''))
      setHitSearchMethod(kbData.retrieval_model?.search_method || 'hybrid_search')
      setHitTopK(kbData.retrieval_model?.top_k || 6)
      setHitReorder(kbData.retrieval_model?.reorder_enabled ?? true)
      setHitMetaMode(kbData.retrieval_model?.metadata_filtering_mode || 'automatic')
      if (!selectedDocId && docsData.length > 0) {
        setSelectedDocId(docsData[0].id)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load Knowledge Base')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadAll()
  }, [kbId])

  useEffect(() => {
    if (!kbId || !lastWorkspaceEvent) return
    if (lastWorkspaceEvent.type?.startsWith('knowledge.')) {
      void api.listKBDocuments(kbId).then(setDocuments).catch(() => {})
      void api.getKnowledgeBase(kbId).then(setKb).catch(() => {})
    }
  }, [kbId, lastWorkspaceEvent?.event_id])

  useEffect(() => {
    if (!kbId || !selectedDocId) {
      setSegments([])
      return
    }
    void api
      .listDocumentSegments(kbId, selectedDocId, segmentQuery)
      .then(setSegments)
      .catch(() => setSegments([]))
  }, [kbId, selectedDocId, segmentQuery])

  const buildRulePayload = () => ({
    pre_processing_rules: [
      { id: 'remove_extra_spaces', enabled: true },
      { id: 'remove_urls_emails', enabled: false },
    ],
    segmentation: {
      separator,
      max_tokens: maxTokens,
      chunk_overlap: chunkOverlap,
    },
    parent_mode: 'paragraph',
    subchunk_segmentation: {
      separator: '\\n',
      max_tokens: 512,
      chunk_overlap: 50,
    },
  })

  const handlePreviewEstimate = async () => {
    if (!kbId || selectedFiles.length === 0) return
    setEstimating(true)
    setError(null)
    try {
      const fd = new FormData()
      fd.append('file', selectedFiles[0])
      fd.append('doc_form', uploadForm)
      fd.append('mode', uploadMode)
      fd.append('process_rule_json', JSON.stringify(buildRulePayload()))
      const est = await api.estimateKBIndexing(kbId, fd)
      setEstimate(est)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to generate chunk preview')
    } finally {
      setEstimating(false)
    }
  }

  const handleUpload = async () => {
    if (!kbId || selectedFiles.length === 0) return
    setUploading(true)
    setError(null)
    setNotice(null)
    try {
      const fd = new FormData()
      selectedFiles.forEach((f) => fd.append('files', f))
      fd.append('doc_form', uploadForm)
      fd.append('mode', uploadMode)
      fd.append('sensitivity', uploadSensitivity)
      fd.append('process_rule_json', JSON.stringify(buildRulePayload()))
      fd.append('run_sync', String(runSyncUpload))
      const created = await api.uploadKBDocuments(kbId, fd)
      setSelectedFiles([])
      setEstimate(null)
      setNotice(`Admitted ${created.length} document(s).`)
      await loadAll()
      if (created[0]) setSelectedDocId(created[0].id)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Document upload failed')
    } finally {
      setUploading(false)
    }
  }

  const openGoogleModal = async () => {
    setShowGoogleModal(true)
    try {
      const ws = await api.getWorkspaceData()
      const candidates = (ws.accessible_resources || []).filter(
        (r) =>
          (r.resource_type === 'google_doc' || r.resource_type === 'google_sheet') &&
          !r.blocked_by_rbac_ceiling
      )
      setGoogleResources(candidates)
    } catch {
      setGoogleResources([])
    }
  }

  const handleSyncGoogle = async () => {
    if (!kbId) return
    const items: Array<{
      source_type: 'google_doc' | 'google_sheet' | 'gmail_thread'
      external_id: string
      title?: string
      web_view_link?: string
    }> = []
    for (const r of googleResources) {
      if (selectedGoogleIds[r.id]) {
        items.push({
          source_type: r.resource_type as 'google_doc' | 'google_sheet',
          external_id: r.external_id,
          title: r.title,
          web_view_link: r.web_view_link || undefined,
        })
      }
    }
    if (gmailThreadId.trim()) {
      items.push({
        source_type: 'gmail_thread',
        external_id: gmailThreadId.trim(),
        title: gmailSubject.trim() || `Gmail Thread ${gmailThreadId.trim()}`,
      })
    }
    if (items.length === 0) return

    setSyncingGoogle(true)
    setError(null)
    try {
      const imported = await api.syncGoogleToKB(kbId, { items, doc_form: uploadForm, run_sync: true })
      setShowGoogleModal(false)
      setSelectedGoogleIds({})
      setGmailThreadId('')
      setGmailSubject('')
      setNotice(`Synced ${imported.length} Google Workspace resource(s) into KB.`)
      await loadAll()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Google Workspace sync failed')
    } finally {
      setSyncingGoogle(false)
    }
  }

  const handleRunHitTest = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!kbId || !hitQuery.trim()) return
    setHitTesting(true)
    setError(null)
    try {
      const manualCond =
        hitMetaMode === 'manual' && hitFilterField.trim()
          ? {
              logical_operator: 'and' as const,
              conditions: [
                {
                  name: hitFilterField.trim(),
                  comparison_operator: hitFilterOp,
                  value: hitFilterVal,
                },
              ],
            }
          : null

      const res = await api.hitTestKnowledgeBase(kbId, {
        query: hitQuery.trim(),
        retrieval_model: {
          search_method: hitSearchMethod,
          top_k: hitTopK,
          reorder_enabled: hitReorder,
          metadata_filtering_mode: hitMetaMode,
        },
        top_k: hitTopK,
        reorder_enabled: hitReorder,
        metadata_filtering_mode: hitMetaMode,
        metadata_filtering_conditions: manualCond,
      })
      setHitResult(res)
      const qRows = await api.listKBQueries(kbId)
      setQueries(qRows)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Hit-testing failed')
    } finally {
      setHitTesting(false)
    }
  }

  const handleSaveSettings = async () => {
    if (!kbId || !kb || !editRetrieval) return
    setSavingSettings(true)
    setError(null)
    try {
      const updated = await api.updateKnowledgeBase(kbId, {
        retrieval_model: editRetrieval,
        summary_index_setting: {
          enable: editSummaryEnable,
          summary_prompt: editSummaryPrompt.trim() || null,
        },
      })
      setKb(updated)
      setNotice('Knowledge Base retrieval & summary settings saved.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save settings')
    } finally {
      setSavingSettings(false)
    }
  }

  const handleAddSegment = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!kbId || !selectedDocId || !newSegContent.trim()) return
    try {
      await api.createDocumentSegment(kbId, selectedDocId, {
        content: newSegContent.trim(),
        answer: newSegAnswer.trim() || undefined,
      })
      setNewSegContent('')
      setNewSegAnswer('')
      const updated = await api.listDocumentSegments(kbId, selectedDocId, segmentQuery)
      setSegments(updated)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create segment')
    }
  }

  const handleAddChild = async (segId: string) => {
    if (!kbId || !selectedDocId) return
    const txt = (newChildBySeg[segId] || '').trim()
    if (!txt) return
    try {
      await api.createSegmentChildChunk(kbId, selectedDocId, segId, txt)
      setNewChildBySeg((prev) => ({ ...prev, [segId]: '' }))
      const updated = await api.listDocumentSegments(kbId, selectedDocId, segmentQuery)
      setSegments(updated)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to add child chunk')
    }
  }

  if (loading && !kb) {
    return (
      <Card className="p-10 text-center text-xs text-slate-500">
        Loading Knowledge Base console...
      </Card>
    )
  }

  if (!kb) {
    return (
      <div className="space-y-4">
        <Link to="/knowledge" className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB]">
          <ArrowLeft className="h-3.5 w-3.5" /> Back to Knowledge Bases
        </Link>
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-xs text-red-700">
          {error || 'Knowledge Base not found or access denied.'}
        </div>
      </div>
    )
  }

  const canEdit = kb.user_relation === 'owner' || kb.user_relation === 'editor'

  return (
    <div className="space-y-5">
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <Link to="/knowledge" className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-[#2563EB] mb-1">
            <ArrowLeft className="h-3.5 w-3.5" /> Knowledge Bases
          </Link>
          <div className="flex flex-wrap items-center gap-2">
            <BookOpen className="h-5 w-5 text-[#2563EB]" />
            <h1 className="text-xl font-bold text-slate-900">{kb.name}</h1>
            <SensitivityBadge sensitivity={kb.default_sensitivity} />
            <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
              {kb.chunk_structure}
            </span>
            <span className="rounded bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700">
              {kb.document_count} docs · {kb.total_tokens.toLocaleString()} tokens
            </span>
          </div>
          {kb.description && <p className="mt-1 text-xs text-slate-500">{kb.description}</p>}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link to="/access">
            <Button variant="outline" size="sm">
              <Users className="h-3.5 w-3.5" /> Share via ReBAC
            </Button>
          </Link>
          {canEdit && (
            <Button variant="outline" size="sm" onClick={() => void openGoogleModal()}>
              <Plug className="h-3.5 w-3.5 text-emerald-600" /> Sync Google Connectors
            </Button>
          )}
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-700">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs text-emerald-800 flex items-center justify-between">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} className="text-emerald-700 hover:underline">
            Dismiss
          </button>
        </div>
      )}

      {/* Navigation Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-2">
        {(
          [
            { key: 'documents', label: 'Documents & Ingestion', icon: FileUp },
            { key: 'segments', label: 'Chunk & Child Inspector', icon: Layers },
            { key: 'hit_testing', label: 'Hit-Testing Playground', icon: FlaskConical },
            { key: 'settings', label: 'Settings & Metadata', icon: Settings },
          ] as const
        ).map((tab) => {
          const Icon = tab.icon
          return (
            <button
              key={tab.key}
              type="button"
              onClick={() => setActiveTab(tab.key)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                activeTab === tab.key
                  ? 'bg-[#2563EB] text-white'
                  : 'bg-white text-slate-600 border border-slate-200 hover:bg-slate-50'
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {tab.label}
            </button>
          )
        })}
      </div>

      {/* TAB 1: Documents & Upload */}
      {activeTab === 'documents' && (
        <div className="space-y-5">
          {canEdit && (
            <Card>
              <CardHeader
                title="Ingest Documents"
                subtitle="Admission gate checks extension allowlist, zip-bomb bounds, SHA-256 integrity & DataInspector taint/sensitivity escalation"
              />
              <div className="p-5 space-y-4">
                <div className="rounded-xl border-2 border-dashed border-slate-300 bg-slate-50/60 p-5 text-center">
                  <input
                    id="kb-file-input"
                    type="file"
                    multiple
                    accept=".pdf,.docx,.xlsx,.xls,.csv,.md,.markdown,.txt,.html,.htm,.json,.yaml,.yml,.xml"
                    onChange={(e) => {
                      setSelectedFiles(Array.from(e.target.files || []))
                      setEstimate(null)
                    }}
                    className="hidden"
                  />
                  <label htmlFor="kb-file-input" className="cursor-pointer inline-flex flex-col items-center gap-2">
                    <FileUp className="h-7 w-7 text-[#2563EB]" />
                    <span className="text-xs font-semibold text-slate-800">
                      Click to choose PDF, DOCX, XLSX, CSV, Markdown, HTML, JSON, or TXT files
                    </span>
                    <span className="text-[11px] text-slate-500">
                      {selectedFiles.length > 0
                        ? `Selected (${selectedFiles.length}): ${selectedFiles.map((f) => f.name).join(', ')}`
                        : 'Files are chunked with Dify ExtractProcessor + scanned by PACT DataInspector'}
                    </span>
                  </label>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                  <div>
                    <label className="block font-semibold text-slate-700 mb-1">Chunk Form</label>
                    <select
                      value={uploadForm}
                      onChange={(e) =>
                        setUploadForm(e.target.value as 'text_model' | 'hierarchical_model' | 'qa_model')
                      }
                      className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 bg-white"
                    >
                      <option value="text_model">Paragraph</option>
                      <option value="hierarchical_model">Parent-Child</option>
                      <option value="qa_model">Q&A Pairs</option>
                    </select>
                  </div>
                  <div>
                    <label className="block font-semibold text-slate-700 mb-1">Initial Sensitivity</label>
                    <select
                      value={uploadSensitivity}
                      onChange={(e) => setUploadSensitivity(e.target.value)}
                      className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 bg-white"
                    >
                      <option value="public">Public</option>
                      <option value="internal">Internal</option>
                      <option value="confidential">Confidential</option>
                      <option value="restricted">Restricted</option>
                    </select>
                  </div>
                  <div>
                    <label className="block font-semibold text-slate-700 mb-1">Segmentation Mode</label>
                    <select
                      value={uploadMode}
                      onChange={(e) => setUploadMode(e.target.value as 'automatic' | 'custom')}
                      className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 bg-white"
                    >
                      <option value="automatic">Automatic (1024 tok)</option>
                      <option value="custom">Custom Rules</option>
                    </select>
                  </div>
                  <div className="flex items-end">
                    <label className="inline-flex items-center gap-2 text-xs text-slate-700 pb-1.5">
                      <input
                        type="checkbox"
                        checked={runSyncUpload}
                        onChange={(e) => setRunSyncUpload(e.target.checked)}
                      />
                      Wait for Indexing
                    </label>
                  </div>
                </div>

                {uploadMode === 'custom' && (
                  <div className="grid grid-cols-3 gap-3 text-xs pt-1">
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">Separator</label>
                      <input
                        value={separator}
                        onChange={(e) => setSeparator(e.target.value)}
                        className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 font-mono"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">Max Tokens</label>
                      <input
                        type="number"
                        min={50}
                        max={4000}
                        value={maxTokens}
                        onChange={(e) => setMaxTokens(Number(e.target.value))}
                        className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">Overlap</label>
                      <input
                        type="number"
                        min={0}
                        max={500}
                        value={chunkOverlap}
                        onChange={(e) => setChunkOverlap(Number(e.target.value))}
                        className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5"
                      />
                    </div>
                  </div>
                )}

                <div className="flex flex-wrap justify-end gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={selectedFiles.length === 0 || estimating}
                    onClick={() => void handlePreviewEstimate()}
                  >
                    {estimating ? 'Estimating...' : 'Preview Chunks (Estimate)'}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    disabled={selectedFiles.length === 0 || uploading}
                    onClick={() => void handleUpload()}
                  >
                    {uploading ? 'Uploading & Indexing...' : 'Upload & Index'}
                  </Button>
                </div>

                {estimate && (
                  <div className="rounded-xl border border-blue-200 bg-blue-50/40 p-4 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span className="font-semibold text-slate-900">
                        Indexing Preview: {estimate.admission.filename}
                      </span>
                      <span className="text-slate-600">
                        {estimate.total_segments} segments · {estimate.total_tokens.toLocaleString()} tokens · Scan: {estimate.admission.scan_status}
                      </span>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-2 max-h-60 overflow-y-auto">
                      {estimate.preview.map((p) => (
                        <div key={p.position} className="rounded-lg border border-slate-200 bg-white p-2.5 text-[11px] space-y-1">
                          <div className="flex justify-between font-semibold text-slate-700">
                            <span>Chunk #{p.position}</span>
                            <span>{p.tokens} tokens</span>
                          </div>
                          <p className="text-slate-600 line-clamp-3">{p.content}</p>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </Card>
          )}

          <Card>
            <CardHeader
              title="Indexed Documents"
              subtitle="Live indexing stage transitions, DataInspector security flags, and lifecycle controls"
              action={
                <Button variant="outline" size="sm" onClick={() => void loadAll()}>
                  <RefreshCw className="h-3.5 w-3.5" /> Refresh
                </Button>
              }
            />
            {documents.length === 0 ? (
              <div className="p-8 text-center text-xs text-slate-500">
                No documents uploaded to this Knowledge Base yet.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-100 bg-slate-50 text-slate-500 uppercase text-[11px]">
                    <tr>
                      <th className="px-4 py-3">Document</th>
                      <th className="px-4 py-3">Form / Source</th>
                      <th className="px-4 py-3">Security & Taint</th>
                      <th className="px-4 py-3">Status</th>
                      <th className="px-4 py-3">Chunks / Tokens</th>
                      <th className="px-4 py-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {documents.map((doc) => (
                      <tr key={doc.id} className={!doc.enabled ? 'opacity-60 bg-slate-50/50' : ''}>
                        <td className="px-4 py-3">
                          <button
                            type="button"
                            onClick={() => {
                              setSelectedDocId(doc.id)
                              setActiveTab('segments')
                            }}
                            className="font-semibold text-slate-900 hover:text-[#2563EB] text-left"
                          >
                            {doc.name}
                          </button>
                          <div className="text-[11px] text-slate-400">{formatDateTime(doc.updated_at)}</div>
                        </td>
                        <td className="px-4 py-3">
                          <div className="text-slate-700">{doc.doc_form}</div>
                          <div className="text-[11px] text-slate-400">{doc.data_source_type}</div>
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <SensitivityBadge sensitivity={doc.sensitivity} />
                            {(doc.is_injection_suspect || doc.external_untrusted_source) && (
                              <span className="inline-flex items-center gap-1 rounded border border-red-200 bg-red-50 px-1.5 py-0.5 text-[10px] font-semibold text-red-700">
                                <ShieldAlert className="h-3 w-3" />
                                {doc.is_injection_suspect ? 'INJECTION TAINTED' : 'EXTERNAL UNTRUSTED'}
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          <StatusPill status={doc.indexing_status} />
                          {doc.error_message && (
                            <p className="mt-1 text-[10px] text-red-600 max-w-xs truncate">{doc.error_message}</p>
                          )}
                        </td>
                        <td className="px-4 py-3 text-slate-600">
                          {doc.segment_count} segs · {doc.tokens.toLocaleString()} tok
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex items-center justify-end gap-1.5">
                            {canEdit && doc.indexing_status === 'indexing' && (
                              <button
                                type="button"
                                onClick={() => void api.pauseKBDocument(kb.id, doc.id).then(loadAll)}
                                title="Pause indexing"
                                className="rounded p-1 hover:bg-slate-100 text-slate-600"
                              >
                                <Pause className="h-3.5 w-3.5" />
                              </button>
                            )}
                            {canEdit && doc.indexing_status === 'paused' && (
                              <button
                                type="button"
                                onClick={() => void api.resumeKBDocument(kb.id, doc.id, true).then(loadAll)}
                                title="Resume indexing"
                                className="rounded p-1 hover:bg-slate-100 text-emerald-600"
                              >
                                <Play className="h-3.5 w-3.5" />
                              </button>
                            )}
                            {canEdit && (doc.indexing_status === 'error' || doc.indexing_status === 'waiting') && (
                              <button
                                type="button"
                                onClick={() => void api.retryKBDocument(kb.id, doc.id, true).then(loadAll)}
                                title="Retry indexing"
                                className="rounded p-1 hover:bg-slate-100 text-blue-600"
                              >
                                <RefreshCw className="h-3.5 w-3.5" />
                              </button>
                            )}
                            {canEdit && (
                              <>
                                <button
                                  type="button"
                                  onClick={() =>
                                    void api
                                      .updateKBDocumentStatus(kb.id, doc.id, doc.enabled ? 'disable' : 'enable')
                                      .then(loadAll)
                                  }
                                  className="rounded border border-slate-200 px-2 py-0.5 text-[11px] hover:bg-slate-50"
                                >
                                  {doc.enabled ? 'Disable' : 'Enable'}
                                </button>
                                <button
                                  type="button"
                                  onClick={() =>
                                    void api
                                      .deleteKBDocument(kb.id, doc.id)
                                      .then(loadAll)
                                  }
                                  title="Delete document & vectors"
                                  className="rounded p-1 text-slate-400 hover:bg-red-50 hover:text-red-600"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                </button>
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </div>
      )}

      {/* TAB 2: Chunk & Child Inspector */}
      {activeTab === 'segments' && (
        <div className="space-y-4">
          <div className="flex flex-col sm:flex-row gap-3">
            <select
              value={selectedDocId}
              onChange={(e) => setSelectedDocId(e.target.value)}
              className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium min-w-[240px]"
            >
              <option value="">Select a document...</option>
              {documents.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name} ({d.segment_count} chunks)
                </option>
              ))}
            </select>
            <div className="relative flex-1">
              <Search className="absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
              <input
                value={segmentQuery}
                onChange={(e) => setSegmentQuery(e.target.value)}
                placeholder="Search segments in selected document..."
                className="w-full rounded-xl border border-slate-200 bg-white py-2 pl-8 pr-3 text-xs"
              />
            </div>
          </div>

          {canEdit && selectedDocId && (
            <Card className="p-4">
              <form onSubmit={handleAddSegment} className="space-y-2">
                <div className="text-xs font-semibold text-slate-800">Add Manual Segment</div>
                <textarea
                  rows={2}
                  value={newSegContent}
                  onChange={(e) => setNewSegContent(e.target.value)}
                  placeholder="Segment content (or Question in Q&A mode)..."
                  className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
                />
                <div className="flex flex-col sm:flex-row gap-2">
                  <input
                    value={newSegAnswer}
                    onChange={(e) => setNewSegAnswer(e.target.value)}
                    placeholder="Optional Answer (Q&A mode)..."
                    className="flex-1 rounded-lg border border-slate-200 px-3 py-1.5 text-xs"
                  />
                  <Button type="submit" size="sm">
                    <Plus className="h-3.5 w-3.5" /> Add & Index Segment
                  </Button>
                </div>
              </form>
            </Card>
          )}

          {segments.length === 0 ? (
            <EmptyState
              icon={<Layers className="h-6 w-6" />}
              title="No Segments Selected"
              description="Choose a completed document to inspect parent chunks, child chunks, summaries, keywords, hit counts, and DataInspector taint flags."
            />
          ) : (
            <div className="space-y-3">
              {segments.map((seg) => {
                const isInj = Boolean(seg.security_flags?.is_injection_suspect)
                return (
                  <Card key={seg.id} className={`p-4 space-y-2.5 ${!seg.enabled ? 'opacity-60' : ''}`}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span className="rounded bg-slate-100 px-2 py-0.5 font-mono font-semibold text-slate-700">
                          Chunk #{seg.position}
                        </span>
                        <span className="text-slate-500">{seg.tokens} tokens · {seg.word_count} words</span>
                        <span className="rounded bg-blue-50 px-2 py-0.5 text-[11px] font-medium text-blue-700">
                          {seg.hit_count} hits
                        </span>
                        {isInj && (
                          <span className="inline-flex items-center gap-1 rounded bg-red-100 px-2 py-0.5 text-[11px] font-semibold text-red-700">
                            <AlertTriangle className="h-3 w-3" /> Suspect Injection Taint
                          </span>
                        )}
                      </div>
                      {canEdit && (
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() =>
                              void api
                                .updateDocumentSegment(kb.id, seg.document_id, seg.id, { enabled: !seg.enabled })
                                .then(() => api.listDocumentSegments(kb.id, selectedDocId, segmentQuery).then(setSegments))
                            }
                            className="rounded border border-slate-200 px-2 py-0.5 text-[11px] hover:bg-slate-50"
                          >
                            {seg.enabled ? 'Disable' : 'Enable'}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              void api
                                .deleteDocumentSegment(kb.id, seg.document_id, seg.id)
                                .then(() => api.listDocumentSegments(kb.id, selectedDocId, segmentQuery).then(setSegments))
                            }
                            className="text-slate-400 hover:text-red-600"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      )}
                    </div>

                    {seg.summary && (
                      <div className="rounded-lg border border-amber-200 bg-amber-50/50 px-3 py-2 text-[11px] text-amber-900">
                        <span className="font-semibold inline-flex items-center gap-1 mr-1">
                          <Sparkles className="h-3 w-3" /> Summary:
                        </span>
                        {seg.summary}
                      </div>
                    )}

                    <pre className="whitespace-pre-wrap font-sans text-xs text-slate-800 bg-slate-50/70 rounded-lg p-3 border border-slate-100">
                      {seg.content}
                    </pre>

                    {seg.answer && (
                      <div className="rounded-lg border border-emerald-200 bg-emerald-50/40 p-3 text-xs text-emerald-900">
                        <span className="font-semibold">Answer: </span>
                        {seg.answer}
                      </div>
                    )}

                    {seg.keywords.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {seg.keywords.map((kw) => (
                          <span key={kw} className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                            #{kw}
                          </span>
                        ))}
                      </div>
                    )}

                    {seg.child_chunks.length > 0 && (
                      <div className="pl-3 border-l-2 border-indigo-200 space-y-1.5 pt-1">
                        <div className="text-[11px] font-semibold text-indigo-700">
                          Child Vector Chunks ({seg.child_chunks.length})
                        </div>
                        {seg.child_chunks.map((c) => (
                          <div key={c.id} className="rounded bg-indigo-50/40 px-2.5 py-1.5 text-[11px] text-slate-700">
                            <span className="font-semibold text-indigo-600 mr-1.5">C{c.position}:</span>
                            {c.content}
                          </div>
                        ))}
                      </div>
                    )}

                    {canEdit && (
                      <div className="flex items-center gap-2 pt-1">
                        <input
                          value={newChildBySeg[seg.id] || ''}
                          onChange={(e) =>
                            setNewChildBySeg((prev) => ({ ...prev, [seg.id]: e.target.value }))
                          }
                          placeholder="Append custom child vector chunk..."
                          className="flex-1 rounded-lg border border-slate-200 px-2.5 py-1 text-[11px]"
                        />
                        <Button type="button" size="sm" variant="outline" onClick={() => void handleAddChild(seg.id)}>
                          + Child Chunk
                        </Button>
                      </div>
                    )}
                  </Card>
                )
              })}
            </div>
          )}
        </div>
      )}

      {/* TAB 3: Hit-Testing Playground */}
      {activeTab === 'hit_testing' && (
        <div className="space-y-5">
          <Card>
            <CardHeader
              title="Hybrid Retrieval & Security Playground"
              subtitle="Test semantic, full-text, keyword, reranking, and KnowledgeFS metadata filters under live 4D RBAC + ReBAC enforcement"
            />
            <form onSubmit={handleRunHitTest} className="p-5 space-y-4">
              <div className="flex flex-col sm:flex-row gap-2">
                <input
                  required
                  value={hitQuery}
                  onChange={(e) => setHitQuery(e.target.value)}
                  placeholder="Enter retrieval test query (e.g. 'What is the MFA grace period?' or 'root SSH keys')..."
                  className="flex-1 rounded-xl border border-slate-200 px-3.5 py-2 text-xs focus:border-[#2563EB] focus:outline-none"
                />
                <Button type="submit" disabled={hitTesting}>
                  <FlaskConical className="h-3.5 w-3.5" />
                  {hitTesting ? 'Searching...' : 'Run Hit Test'}
                </Button>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Retrieval Method</label>
                  <select
                    value={hitSearchMethod}
                    onChange={(e) =>
                      setHitSearchMethod(e.target.value as RetrievalSettingsConfig['search_method'])
                    }
                    className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 bg-white"
                  >
                    <option value="hybrid_search">Hybrid (Vector + FTS)</option>
                    <option value="semantic_search">Semantic Vector</option>
                    <option value="full_text_search">PostgreSQL FTS</option>
                    <option value="keyword_search">Jieba Keyword</option>
                  </select>
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Top-K</label>
                  <input
                    type="number"
                    min={1}
                    max={25}
                    value={hitTopK}
                    onChange={(e) => setHitTopK(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Metadata Filter</label>
                  <select
                    value={hitMetaMode}
                    onChange={(e) =>
                      setHitMetaMode(e.target.value as 'disabled' | 'manual' | 'automatic')
                    }
                    className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 bg-white"
                  >
                    <option value="automatic">Automatic (NL2Filter)</option>
                    <option value="manual">Manual Condition</option>
                    <option value="disabled">Disabled</option>
                  </select>
                </div>
                <div className="flex items-end pb-1.5">
                  <label className="inline-flex items-center gap-2 text-slate-700">
                    <input
                      type="checkbox"
                      checked={hitReorder}
                      onChange={(e) => setHitReorder(e.target.checked)}
                    />
                    Context Reorder
                  </label>
                </div>
              </div>

              {hitMetaMode === 'manual' && (
                <div className="grid grid-cols-3 gap-2 pt-1 text-xs">
                  <input
                    value={hitFilterField}
                    onChange={(e) => setHitFilterField(e.target.value)}
                    placeholder="Field name (e.g. department)"
                    className="rounded-lg border border-slate-200 px-2.5 py-1.5"
                  />
                  <select
                    value={hitFilterOp}
                    onChange={(e) => setHitFilterOp(e.target.value)}
                    className="rounded-lg border border-slate-200 px-2.5 py-1.5 bg-white"
                  >
                    <option value="is">is / =</option>
                    <option value="contains">contains</option>
                    <option value=">">&gt;</option>
                    <option value="<">&lt;</option>
                  </select>
                  <input
                    value={hitFilterVal}
                    onChange={(e) => setHitFilterVal(e.target.value)}
                    placeholder="Value"
                    className="rounded-lg border border-slate-200 px-2.5 py-1.5"
                  />
                </div>
              )}
            </form>
          </Card>

          {hitResult && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs">
                <span className="font-semibold text-slate-800">
                  {hitResult.hits.length} authorized hit(s) in {hitResult.latency_ms}ms
                </span>
                <SensitivityBadge sensitivity={hitResult.max_sensitivity} />
                {hitResult.filtered_out_security_count > 0 && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 font-semibold text-amber-800">
                    <ShieldAlert className="h-3.5 w-3.5" />
                    {hitResult.filtered_out_security_count} doc(s) blocked by RBAC / ReBAC gate
                  </span>
                )}
                {hitResult.any_tainted && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-red-200 bg-red-50 px-2.5 py-0.5 font-semibold text-red-700">
                    <AlertTriangle className="h-3.5 w-3.5" /> Tainted Evidence Present
                  </span>
                )}
              </div>

              {hitResult.hits.map((h) => (
                <Card key={h.segment_id} className="p-4 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="rounded bg-[#2563EB] px-2 py-0.5 font-bold text-white">
                        #{h.position}
                      </span>
                      <span className="font-semibold text-slate-900">{h.document_name}</span>
                      <SensitivityBadge sensitivity={h.sensitivity} />
                      {h.tainted && (
                        <span className="rounded bg-red-100 px-2 py-0.5 text-[10px] font-semibold text-red-700">
                          TAINTED ({h.taint_tags.join(', ') || 'external'})
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-2 text-[11px] text-slate-600 font-mono">
                      <span className="font-bold text-slate-900">Score: {h.score.toFixed(4)}</span>
                      {h.vector_score !== null && h.vector_score !== undefined && (
                        <span>vec={h.vector_score.toFixed(3)}</span>
                      )}
                      {h.fts_score !== null && h.fts_score !== undefined && (
                        <span>fts={h.fts_score.toFixed(3)}</span>
                      )}
                      {h.keyword_score !== null && h.keyword_score !== undefined && (
                        <span>kw={h.keyword_score.toFixed(3)}</span>
                      )}
                    </div>
                  </div>
                  <p className="text-xs text-slate-700 whitespace-pre-wrap">{h.content}</p>
                  {h.answer && (
                    <div className="rounded-lg bg-emerald-50/50 border border-emerald-200 px-3 py-2 text-xs text-emerald-900">
                      <span className="font-semibold">Answer: </span>
                      {h.answer}
                    </div>
                  )}
                  {h.child_chunks.length > 0 && (
                    <div className="text-[11px] text-indigo-700">
                      Matched Child Chunks: {h.child_chunks.map((c) => c.content).join(' | ')}
                    </div>
                  )}
                </Card>
              ))}
            </div>
          )}

          {queries.length > 0 && (
            <Card>
              <CardHeader title="Recent KB Retrieval Audit" subtitle="Logged RBAC-filtered queries & security blocks" />
              <div className="divide-y divide-slate-100 text-xs">
                {queries.slice(0, 10).map((q) => (
                  <div key={q.id} className="px-4 py-2.5 flex items-center justify-between gap-3">
                    <div className="truncate font-medium text-slate-800">{q.query_text}</div>
                    <div className="flex items-center gap-3 shrink-0 text-[11px] text-slate-500">
                      <span>{q.retrieval_method}</span>
                      <span>{q.result_count} hits</span>
                      {q.filtered_out_security_count > 0 && (
                        <span className="text-amber-700 font-semibold">
                          {q.filtered_out_security_count} blocked
                        </span>
                      )}
                      <span>{q.latency_ms.toFixed(1)}ms</span>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </div>
      )}

      {/* TAB 4: Settings & Metadata */}
      {activeTab === 'settings' && editRetrieval && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <Card>
            <CardHeader title="Retrieval & Summary Config" subtitle="Tune default weights, reorder & summary index" />
            <div className="p-5 space-y-3 text-xs">
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Default Search Method</label>
                <select
                  disabled={!canEdit}
                  value={editRetrieval.search_method}
                  onChange={(e) =>
                    setEditRetrieval({
                      ...editRetrieval,
                      search_method: e.target.value as RetrievalSettingsConfig['search_method'],
                    })
                  }
                  className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 bg-white"
                >
                  <option value="hybrid_search">Hybrid Search</option>
                  <option value="semantic_search">Semantic Search</option>
                  <option value="full_text_search">Full-Text Search</option>
                  <option value="keyword_search">Keyword Search</option>
                </select>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Top-K</label>
                  <input
                    disabled={!canEdit}
                    type="number"
                    value={editRetrieval.top_k}
                    onChange={(e) => setEditRetrieval({ ...editRetrieval, top_k: Number(e.target.value) })}
                    className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Metadata Filtering</label>
                  <select
                    disabled={!canEdit}
                    value={editRetrieval.metadata_filtering_mode}
                    onChange={(e) =>
                      setEditRetrieval({
                        ...editRetrieval,
                        metadata_filtering_mode: e.target.value as 'disabled' | 'manual' | 'automatic',
                      })
                    }
                    className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 bg-white"
                  >
                    <option value="automatic">Automatic</option>
                    <option value="manual">Manual</option>
                    <option value="disabled">Disabled</option>
                  </select>
                </div>
              </div>
              <label className="flex items-center gap-2 text-slate-700">
                <input
                  disabled={!canEdit}
                  type="checkbox"
                  checked={editRetrieval.reorder_enabled}
                  onChange={(e) => setEditRetrieval({ ...editRetrieval, reorder_enabled: e.target.checked })}
                />
                Enable Lost-in-the-Middle Context Reorder
              </label>
              <label className="flex items-center gap-2 text-slate-700">
                <input
                  disabled={!canEdit}
                  type="checkbox"
                  checked={editSummaryEnable}
                  onChange={(e) => setEditSummaryEnable(e.target.checked)}
                />
                Enable Dual-Vector Summary Index
              </label>
              {editSummaryEnable && (
                <textarea
                  disabled={!canEdit}
                  rows={2}
                  value={editSummaryPrompt}
                  onChange={(e) => setEditSummaryPrompt(e.target.value)}
                  placeholder="Optional custom summary prompt..."
                  className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5"
                />
              )}
              {canEdit && (
                <Button size="sm" disabled={savingSettings} onClick={() => void handleSaveSettings()}>
                  {savingSettings ? 'Saving...' : 'Save Configuration'}
                </Button>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader title="Metadata Schema" subtitle="Intersection fields available for KnowledgeFS manual & NL filters" />
            <div className="p-5 space-y-4 text-xs">
              {canEdit && (
                <div className="flex gap-2">
                  <input
                    value={newFieldName}
                    onChange={(e) => setNewFieldName(e.target.value)}
                    placeholder="Field name (e.g. department)"
                    className="flex-1 rounded-lg border border-slate-200 px-2.5 py-1.5"
                  />
                  <select
                    value={newFieldType}
                    onChange={(e) => setNewFieldType(e.target.value as 'string' | 'number' | 'time')}
                    className="rounded-lg border border-slate-200 px-2 py-1.5 bg-white"
                  >
                    <option value="string">string</option>
                    <option value="number">number</option>
                    <option value="time">time</option>
                  </select>
                  <Button
                    size="sm"
                    onClick={() => {
                      if (!newFieldName.trim()) return
                      void api
                        .createKBMetadataField(kb.id, { name: newFieldName.trim(), type: newFieldType })
                        .then((f) => {
                          setMetadataFields((prev) => [...prev, f])
                          setNewFieldName('')
                        })
                        .catch((err) => setError(err instanceof Error ? err.message : 'Failed'))
                    }}
                  >
                    Add
                  </Button>
                </div>
              )}
              <div className="divide-y divide-slate-100">
                {metadataFields.length === 0 ? (
                  <p className="text-slate-400">No metadata fields declared yet (auto-discovered on upload).</p>
                ) : (
                  metadataFields.map((mf) => (
                    <div key={mf.id} className="py-2 flex items-center justify-between">
                      <div>
                        <span className="font-mono font-semibold text-slate-800">{mf.name}</span>
                        <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                          {mf.type}
                        </span>
                      </div>
                      {canEdit && (
                        <button
                          type="button"
                          onClick={() =>
                            void api
                              .deleteKBMetadataField(kb.id, mf.id)
                              .then(() =>
                                setMetadataFields((prev) => prev.filter((item) => item.id !== mf.id))
                              )
                          }
                          className="text-slate-400 hover:text-red-600"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  ))
                )}
              </div>
            </div>
          </Card>
        </div>
      )}

      {/* Google Connector Sync Modal */}
      {showGoogleModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-xs">
          <Card className="w-full max-w-lg max-h-[85vh] overflow-y-auto">
            <CardHeader
              title="Sync Google Connectors into KB"
              subtitle="Import Google Docs, Sheets, or Gmail threads via PACT OAuth with untrusted taint preservation"
              action={
                <button type="button" onClick={() => setShowGoogleModal(false)} className="text-xs text-slate-500">
                  Close
                </button>
              }
            />
            <div className="p-5 space-y-4 text-xs">
              <div>
                <div className="font-semibold text-slate-800 mb-2">Synced Google Docs & Sheets</div>
                {googleResources.length === 0 ? (
                  <p className="text-slate-500">No synced Google Docs/Sheets found. Visit Google Connectors to sync files first.</p>
                ) : (
                  <div className="space-y-1.5 max-h-48 overflow-y-auto">
                    {googleResources.map((r) => (
                      <label key={r.id} className="flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-2">
                        <input
                          type="checkbox"
                          checked={Boolean(selectedGoogleIds[r.id])}
                          onChange={(e) =>
                            setSelectedGoogleIds((prev) => ({ ...prev, [r.id]: e.target.checked }))
                          }
                        />
                        <span className="font-medium text-slate-800 flex-1 truncate">{r.title}</span>
                        <SensitivityBadge sensitivity={r.sensitivity} />
                      </label>
                    ))}
                  </div>
                )}
              </div>

              <div className="pt-2 border-t border-slate-100 space-y-2">
                <div className="font-semibold text-slate-800">Optional Gmail Thread Import (Untrusted Tainted)</div>
                <input
                  value={gmailThreadId}
                  onChange={(e) => setGmailThreadId(e.target.value)}
                  placeholder="Gmail Thread ID"
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5"
                />
                <input
                  value={gmailSubject}
                  onChange={(e) => setGmailSubject(e.target.value)}
                  placeholder="Display title (optional)"
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5"
                />
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <Button variant="outline" size="sm" onClick={() => setShowGoogleModal(false)}>
                  Cancel
                </Button>
                <Button size="sm" disabled={syncingGoogle} onClick={() => void handleSyncGoogle()}>
                  {syncingGoogle ? 'Importing...' : 'Import & Index Selected'}
                </Button>
              </div>
            </div>
          </Card>
        </div>
      )}
    </div>
  )
}
