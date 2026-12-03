import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { GitBranch, ShieldAlert } from 'lucide-react'
import { api } from '@/lib/api'
import type { Incident, IncidentDetailBundle, IncidentNodeData } from '@/types'
import { AttackChainGraph } from '@/components/AttackChainGraph'
import { Card, CardHeader, EmptyState, SeverityBadge, StatusPill } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'

export function AttackExplorerPage() {
  const [incidents, setIncidents] = useState<Incident[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [bundle, setBundle] = useState<IncidentDetailBundle | null>(null)
  const [selectedNode, setSelectedNode] = useState<IncidentNodeData | null>(null)
  const [loading, setLoading] = useState(true)

  const loadIncidents = useCallback(async () => {
    try {
      const list = await api.listIncidents()
      setIncidents(list)
      if (list.length > 0 && !selectedId) {
        setSelectedId(list[0].id)
      }
    } finally {
      setLoading(false)
    }
  }, [selectedId])

  useEffect(() => {
    void loadIncidents()
  }, [loadIncidents])

  useEffect(() => {
    if (!selectedId) return
    setSelectedNode(null)
    void api.getIncidentDetail(selectedId).then(setBundle)
  }, [selectedId])

  if (loading) {
    return <div className="h-64 animate-pulse rounded-xl bg-white border border-slate-200" />
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold tracking-tight text-slate-900">Attack Explorer</h1>
        <p className="text-sm text-slate-500">
          Interactive attack-chain reconstruction showing how untrusted content triggers tool proposals and how PACT responds.
        </p>
      </div>

      {incidents.length === 0 ? (
        <EmptyState
          icon={<GitBranch className="h-6 w-6" />}
          title="No incidents recorded yet"
          description="Run the Indirect Prompt Injection demo in Agent Workspace to generate an attack chain."
        />
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          {/* Left list of incidents */}
          <Card className="lg:col-span-4">
            <CardHeader title="Recorded Incidents" subtitle={`${incidents.length} chain(s)`} />
            <div className="divide-y divide-slate-100 max-h-[540px] overflow-y-auto">
              {incidents.map((inc) => (
                <button
                  key={inc.id}
                  type="button"
                  onClick={() => setSelectedId(inc.id)}
                  className={`w-full text-left px-4 py-3.5 transition-colors ${
                    selectedId === inc.id ? 'bg-blue-50/70 border-l-4 border-[#2563EB]' : 'hover:bg-slate-50'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <SeverityBadge severity={inc.severity} />
                    <StatusPill status={inc.status} />
                  </div>
                  <div className="mt-1.5 text-xs font-semibold text-slate-900">{inc.title}</div>
                  <div className="mt-1 text-[11px] text-slate-500 line-clamp-2">{inc.summary}</div>
                  <div className="mt-1 text-[10px] text-slate-400">{formatDateTime(inc.created_at)}</div>
                </button>
              ))}
            </div>
          </Card>

          {/* Right Graph + Node Inspector */}
          <div className="lg:col-span-8 space-y-6">
            {bundle && (
              <Card>
                <CardHeader
                  title={bundle.incident.title}
                  subtitle={bundle.incident.summary}
                  action={
                    <Link
                      to={`/tasks/${bundle.incident.task_id}`}
                      className="text-xs font-semibold text-[#2563EB] hover:underline"
                    >
                      Open Task Trace →
                    </Link>
                  }
                />
                <div className="p-5 space-y-4">
                  <AttackChainGraph
                    incident={bundle.incident}
                    selectedNodeId={selectedNode?.id}
                    onSelectNode={setSelectedNode}
                    heightClass="h-[400px]"
                  />

                  {selectedNode ? (
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-3">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <ShieldAlert className="h-4 w-4 text-[#2563EB]" />
                          <span className="text-sm font-bold text-slate-900">{selectedNode.label}</span>
                          <StatusPill status={selectedNode.status} />
                        </div>
                        <span className="text-xs font-mono text-slate-500">{selectedNode.node_key}</span>
                      </div>
                      <p className="text-xs text-slate-600">{selectedNode.subtitle}</p>

                      {selectedNode.action_id && bundle.actions[selectedNode.action_id] && (
                        <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs space-y-1">
                          <div className="font-semibold text-slate-800">Correlated Tool Action</div>
                          <div className="font-mono text-slate-600">
                            {bundle.actions[selectedNode.action_id].tool_name}(
                            {bundle.actions[selectedNode.action_id].arguments_summary})
                          </div>
                          <div className="text-slate-600">
                            Result: {bundle.actions[selectedNode.action_id].result_summary}
                          </div>
                        </div>
                      )}

                      {selectedNode.decision_id && bundle.decisions[selectedNode.decision_id] && (
                        <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs space-y-1.5">
                          <div className="flex items-center justify-between">
                            <span className="font-semibold text-slate-800">PACT Gateway Decision</span>
                            <span className="font-bold text-slate-900">
                              Risk {bundle.decisions[selectedNode.decision_id].risk_score}/100
                            </span>
                          </div>
                          <p className="text-slate-700">
                            {bundle.decisions[selectedNode.decision_id].explanation}
                          </p>
                          <div className="flex flex-wrap gap-1">
                            {bundle.decisions[selectedNode.decision_id].reason_codes.map((rc) => (
                              <span
                                key={rc}
                                className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-700"
                              >
                                {rc}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}

                      {selectedNode.event_id && bundle.events[selectedNode.event_id] && (
                        <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs space-y-1">
                          <div className="font-semibold text-slate-800">Correlated Event</div>
                          <div className="text-slate-700">{bundle.events[selectedNode.event_id].title}</div>
                          <div className="text-slate-500">{bundle.events[selectedNode.event_id].message}</div>
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-500 text-center">
                      Click any node in the graph above to inspect its linked action, policy decision, and event telemetry.
                    </div>
                  )}
                </div>
              </Card>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
