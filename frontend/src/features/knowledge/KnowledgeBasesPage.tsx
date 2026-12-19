import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  BookOpen,
  Database,
  FileText,
  Layers,
  Plus,
  Search,
  Shield,
  Sliders,
  Sparkles,
  Trash2,
  Users,
  X,
} from 'lucide-react'
import { api, getCachedData } from '@/lib/api'
import type { KnowledgeBase } from '@/types'
import { Button, Card, CardHeader, EmptyState, SensitivityBadge } from '@/components/ui/primitives'

export function KnowledgeBasesPage() {
  const navigate = useNavigate()
  const [bases, setBases] = useState<KnowledgeBase[]>(() => getCachedData<KnowledgeBase[]>('/knowledge/bases') ?? [])
  const [search, setSearch] = useState('')
  const [loading, setLoading] = useState(() => !getCachedData<KnowledgeBase[]>('/knowledge/bases'))
  const [error, setError] = useState<string | null>(null)
  const [showCreate, setShowCreate] = useState(false)
  const [submitting, setSubmitting] = useState(false)

  // Creation wizard state
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [indexingTechnique, setIndexingTechnique] = useState<'high_quality' | 'economy'>('high_quality')
  const [chunkStructure, setChunkStructure] = useState<'text_model' | 'hierarchical_model' | 'qa_model'>('text_model')
  const [defaultSensitivity, setDefaultSensitivity] = useState<'public' | 'internal' | 'confidential' | 'restricted'>('internal')
  const [searchMethod, setSearchMethod] = useState<'hybrid_search' | 'semantic_search' | 'full_text_search' | 'keyword_search'>('hybrid_search')
  const [vectorWeight, setVectorWeight] = useState(0.7)
  const [topK, setTopK] = useState(6)
  const [summaryEnable, setSummaryEnable] = useState(false)
  const [reorderEnable, setReorderEnable] = useState(true)
  const [metadataMode, setMetadataMode] = useState<'disabled' | 'manual' | 'automatic'>('automatic')

  const loadBases = async (q?: string) => {
    const key = q && q.trim() ? `/knowledge/bases?q=${encodeURIComponent(q.trim())}` : '/knowledge/bases'
    if (!getCachedData<KnowledgeBase[]>(key)) setLoading(true)
    setError(null)
    try {
      const data = await api.listKnowledgeBases(q)
      setBases(data)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load knowledge bases')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadBases()
  }, [])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return
    setSubmitting(true)
    setError(null)
    try {
      const created = await api.createKnowledgeBase({
        name: name.trim(),
        description: description.trim(),
        indexing_technique: indexingTechnique,
        chunk_structure: chunkStructure,
        default_sensitivity: defaultSensitivity,
        summary_index_setting: { enable: summaryEnable },
        retrieval_model: {
          search_method: searchMethod,
          reranking_enable: true,
          reranking_mode: 'weighted_score',
          weights: {
            weight_type: 'customized',
            vector_setting: { vector_weight: Number(vectorWeight.toFixed(2)) },
            keyword_setting: { keyword_weight: Number((1 - vectorWeight).toFixed(2)) },
          },
          top_k: topK,
          reorder_enabled: reorderEnable,
          metadata_filtering_mode: metadataMode,
        },
      })
      setShowCreate(false)
      setName('')
      setDescription('')
      navigate(`/knowledge/${created.id}`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create knowledge base')
    } finally {
      setSubmitting(false)
    }
  }

  const handleDelete = async (kb: KnowledgeBase) => {
    if (!window.confirm(`Delete Knowledge Base "${kb.name}" and all indexed chunks?`)) return
    try {
      await api.deleteKnowledgeBase(kb.id)
      setBases((prev) => prev.filter((item) => item.id !== kb.id))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Delete failed')
    }
  }

  const structureLabel = (s: string) => {
    if (s === 'hierarchical_model') return 'Parent-Child'
    if (s === 'qa_model') return 'Q&A Pairs'
    return 'Paragraph'
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <BookOpen className="h-5 w-5 text-[#2563EB]" />
            <h1 className="text-xl font-bold text-slate-900">Knowledge Bases</h1>
            <span className="rounded-full bg-blue-50 border border-blue-200 px-2.5 py-0.5 text-[11px] font-semibold text-blue-700">
              PACT V3 Hybrid RAG
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-500">
            Ingest enterprise documents and Google Workspace files with DataInspector quarantine, PGVector hybrid retrieval, and 4D RBAC + ReBAC access boundaries.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Link to="/access">
            <Button variant="outline" size="sm">
              <Users className="h-3.5 w-3.5" />
              ReBAC Sharing
            </Button>
          </Link>
          <Button size="sm" onClick={() => setShowCreate(true)}>
            <Plus className="h-4 w-4" />
            Create Knowledge Base
          </Button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-700">
          {error}
        </div>
      )}

      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void loadBases(search)
            }}
            placeholder="Filter accessible Knowledge Bases by name or description..."
            className="w-full rounded-xl border border-slate-200 bg-white py-2 pl-9 pr-3 text-xs focus:border-[#2563EB] focus:outline-none"
          />
        </div>
        <Button variant="outline" size="sm" onClick={() => void loadBases(search)}>
          Search
        </Button>
      </div>

      {loading ? (
        <Card className="p-10 text-center text-xs text-slate-500">
          Loading accessible Knowledge Bases...
        </Card>
      ) : bases.length === 0 ? (
        <EmptyState
          icon={<Database className="h-6 w-6" />}
          title="No Knowledge Bases Found"
          description="Create a Knowledge Base to ingest handbooks, PDFs, spreadsheets, or Google Docs, or ask an admin/manager to share one via ReBAC."
          action={
            <Button size="sm" onClick={() => setShowCreate(true)}>
              <Plus className="h-4 w-4" />
              New Knowledge Base
            </Button>
          }
        />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {bases.map((kb) => (
            <Card key={kb.id} className="flex flex-col justify-between hover:border-blue-300 transition-colors">
              <div className="p-5 space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <Link to={`/knowledge/${kb.id}`} className="group">
                    <h3 className="text-sm font-semibold text-slate-900 group-hover:text-[#2563EB]">
                      {kb.name}
                    </h3>
                  </Link>
                  <SensitivityBadge sensitivity={kb.default_sensitivity} />
                </div>

                <p className="text-xs text-slate-600 line-clamp-2 min-h-[2rem]">
                  {kb.description || 'Enterprise RAG Knowledge Base protected by PACT 4D Gateway.'}
                </p>

                <div className="flex flex-wrap gap-1.5">
                  <span className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                    <Layers className="h-3 w-3 text-slate-500" />
                    {structureLabel(kb.chunk_structure)}
                  </span>
                  <span className="inline-flex items-center gap-1 rounded-md bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700">
                    <Sliders className="h-3 w-3" />
                    {kb.indexing_technique === 'high_quality' ? 'Vector + Hybrid' : 'Economy Keyword'}
                  </span>
                  {Boolean(kb.summary_index_setting?.enable) && (
                    <span className="inline-flex items-center gap-1 rounded-md bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                      <Sparkles className="h-3 w-3" />
                      Summary Index
                    </span>
                  )}
                  <span className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 capitalize">
                    <Shield className="h-3 w-3 text-emerald-600" />
                    {kb.user_relation}
                  </span>
                </div>
              </div>

              <div className="flex items-center justify-between border-t border-slate-100 px-5 py-3 bg-slate-50/50 rounded-b-xl">
                <div className="flex items-center gap-3 text-[11px] text-slate-500">
                  <span className="inline-flex items-center gap-1">
                    <FileText className="h-3.5 w-3.5" />
                    {kb.document_count} docs
                  </span>
                  <span>{kb.total_tokens.toLocaleString()} tokens</span>
                </div>
                <div className="flex items-center gap-2">
                  {kb.user_relation === 'owner' && (
                    <button
                      type="button"
                      onClick={() => void handleDelete(kb)}
                      title="Delete Knowledge Base"
                      className="rounded p-1 text-slate-400 hover:bg-red-50 hover:text-red-600"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                  <Link
                    to={`/knowledge/${kb.id}`}
                    className="text-xs font-semibold text-[#2563EB] hover:underline"
                  >
                    Open Console →
                  </Link>
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}

      {showCreate && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-xs">
          <Card className="w-full max-w-2xl max-h-[90vh] overflow-y-auto">
            <CardHeader
              title="Create V3 Knowledge Base"
              subtitle="Configure indexing strategy, chunk topology, summary augmentation, and RBAC sensitivity ceiling"
              action={
                <button
                  type="button"
                  onClick={() => setShowCreate(false)}
                  className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                >
                  <X className="h-4 w-4" />
                </button>
              }
            />
            <form onSubmit={handleCreate} className="p-5 space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div className="sm:col-span-2">
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Knowledge Base Name
                  </label>
                  <input
                    required
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="e.g., Enterprise Policies & Engineering Corpus"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs focus:border-[#2563EB] focus:outline-none"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Description
                  </label>
                  <textarea
                    rows={2}
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    placeholder="Describe corpus scope for automatic multi-KB routing..."
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs focus:border-[#2563EB] focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Chunk Structure
                  </label>
                  <select
                    value={chunkStructure}
                    onChange={(e) =>
                      setChunkStructure(e.target.value as 'text_model' | 'hierarchical_model' | 'qa_model')
                    }
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs bg-white"
                  >
                    <option value="text_model">Paragraph (text_model)</option>
                    <option value="hierarchical_model">Parent-Child (hierarchical_model)</option>
                    <option value="qa_model">Q&A Pairs (qa_model)</option>
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Default Sensitivity Ceiling
                  </label>
                  <select
                    value={defaultSensitivity}
                    onChange={(e) =>
                      setDefaultSensitivity(
                        e.target.value as 'public' | 'internal' | 'confidential' | 'restricted'
                      )
                    }
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs bg-white"
                  >
                    <option value="public">Public</option>
                    <option value="internal">Internal</option>
                    <option value="confidential">Confidential</option>
                    <option value="restricted">Restricted</option>
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Indexing Technique
                  </label>
                  <select
                    value={indexingTechnique}
                    onChange={(e) =>
                      setIndexingTechnique(e.target.value as 'high_quality' | 'economy')
                    }
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs bg-white"
                  >
                    <option value="high_quality">High Quality (PGVector + FTS + Keywords)</option>
                    <option value="economy">Economy (Jieba Keyword Index Only)</option>
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Retrieval Search Method
                  </label>
                  <select
                    value={searchMethod}
                    onChange={(e) =>
                      setSearchMethod(
                        e.target.value as
                          | 'hybrid_search'
                          | 'semantic_search'
                          | 'full_text_search'
                          | 'keyword_search'
                      )
                    }
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs bg-white"
                  >
                    <option value="hybrid_search">Hybrid (Vector + FTS Weighted)</option>
                    <option value="semantic_search">Semantic Cosine Vector</option>
                    <option value="full_text_search">PostgreSQL Full-Text Search</option>
                    <option value="keyword_search">Jieba Keyword Lookup</option>
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Hybrid Vector / Keyword Weight ({Math.round(vectorWeight * 100)}% /{' '}
                    {Math.round((1 - vectorWeight) * 100)}%)
                  </label>
                  <input
                    type="range"
                    min={0.1}
                    max={0.9}
                    step={0.05}
                    value={vectorWeight}
                    onChange={(e) => setVectorWeight(Number(e.target.value))}
                    className="w-full accent-[#2563EB]"
                  />
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Top-K</label>
                    <input
                      type="number"
                      min={1}
                      max={30}
                      value={topK}
                      onChange={(e) => setTopK(Number(e.target.value))}
                      className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-xs"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">
                      Metadata Filter
                    </label>
                    <select
                      value={metadataMode}
                      onChange={(e) =>
                        setMetadataMode(e.target.value as 'disabled' | 'manual' | 'automatic')
                      }
                      className="w-full rounded-lg border border-slate-200 px-2 py-1.5 text-xs bg-white"
                    >
                      <option value="automatic">Automatic</option>
                      <option value="manual">Manual</option>
                      <option value="disabled">Disabled</option>
                    </select>
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap gap-5 pt-1">
                <label className="inline-flex items-center gap-2 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={summaryEnable}
                    onChange={(e) => setSummaryEnable(e.target.checked)}
                    className="rounded border-slate-300"
                  />
                  Generate Dual-Vector Summary Index
                </label>
                <label className="inline-flex items-center gap-2 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={reorderEnable}
                    onChange={(e) => setReorderEnable(e.target.checked)}
                    className="rounded border-slate-300"
                  />
                  Lost-in-the-Middle Context Reordering
                </label>
              </div>

              <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
                <Button type="button" variant="outline" onClick={() => setShowCreate(false)}>
                  Cancel
                </Button>
                <Button type="submit" disabled={submitting}>
                  {submitting ? 'Creating...' : 'Create Knowledge Base'}
                </Button>
              </div>
            </form>
          </Card>
        </div>
      )}
    </div>
  )
}
