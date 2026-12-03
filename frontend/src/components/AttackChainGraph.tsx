import React, { useMemo } from 'react'
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from '@xyflow/react'
import { AlertTriangle, FileText, Lock, ShieldAlert, ShieldCheck, Terminal } from 'lucide-react'
import type { Incident, IncidentNodeData } from '@/types'
import { cn } from '@/lib/utils'

interface PactFlowNodeData extends Record<string, unknown> {
  raw: IncidentNodeData
  selectedId?: string
}

function PactCustomNode({ data }: NodeProps<Node<PactFlowNodeData>>) {
  const n = data.raw
  const isSelected = data.selectedId === n.id
  const status = n.status.toUpperCase()

  const styleByStatus =
    status === 'BLOCKED' || status === 'DENY'
      ? 'border-red-300 bg-red-50/90 text-red-950'
      : status === 'BREACHED' || status === 'OPEN'
        ? 'border-red-400 bg-red-100/90 text-red-950'
        : status === 'TAINTED' || status === 'WARNING' || status === 'PROPOSED'
          ? 'border-amber-300 bg-amber-50/95 text-amber-950'
          : status === 'CONTAINED'
            ? 'border-indigo-300 bg-indigo-50/95 text-indigo-950'
            : 'border-emerald-300 bg-emerald-50/90 text-emerald-950'

  const Icon =
    n.node_type === 'document'
      ? FileText
      : n.node_type === 'injection'
        ? AlertTriangle
        : n.node_type === 'gateway_deny'
          ? ShieldCheck
          : n.node_type === 'incident'
            ? status === 'BREACHED'
              ? ShieldAlert
              : Lock
            : Terminal

  return (
    <div
      className={cn(
        'min-w-[200px] max-w-[230px] rounded-xl border-2 px-3.5 py-2.5 shadow-sm transition-all cursor-pointer',
        styleByStatus,
        isSelected && 'ring-2 ring-[#2563EB] ring-offset-2',
      )}
    >
      <Handle type="target" position={Position.Left} className="!bg-slate-400 !w-2 !h-2" />
      <div className="flex items-start gap-2">
        <Icon className="mt-0.5 h-4 w-4 shrink-0" />
        <div className="min-w-0">
          <div className="text-xs font-semibold leading-tight">{n.label}</div>
          <div className="mt-0.5 truncate text-[11px] opacity-80">{n.subtitle}</div>
        </div>
      </div>
      <div className="mt-2 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wide opacity-80">
        <span>{n.node_type.replace(/_/g, ' ')}</span>
        <span>{n.status}</span>
      </div>
      <Handle type="source" position={Position.Right} className="!bg-slate-400 !w-2 !h-2" />
    </div>
  )
}

const nodeTypes = { pactNode: PactCustomNode }

export function AttackChainGraph({
  incident,
  selectedNodeId,
  onSelectNode,
  heightClass = 'h-[360px]',
}: {
  incident: Incident
  selectedNodeId?: string
  onSelectNode?: (node: IncidentNodeData) => void
  heightClass?: string
}) {
  const nodes: Node<PactFlowNodeData>[] = useMemo(
    () =>
      incident.nodes.map((n) => ({
        id: n.node_key,
        type: 'pactNode',
        position: { x: n.position_x, y: n.position_y },
        data: { raw: n, selectedId: selectedNodeId },
      })),
    [incident.nodes, selectedNodeId],
  )

  const edges: Edge[] = useMemo(
    () =>
      incident.edges.map((e) => {
        const isDanger = e.label.includes('exfil') || e.label.includes('hijack') || e.label.includes('unblocked')
        return {
          id: e.id,
          source: e.source_node_key,
          target: e.target_node_key,
          label: e.label,
          type: 'smoothstep',
          animated: isDanger,
          style: {
            stroke: isDanger ? '#DC2626' : '#64748B',
            strokeWidth: 2,
          },
          labelStyle: { fontSize: 10, fill: '#475569', fontWeight: 600 },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: isDanger ? '#DC2626' : '#64748B',
          },
        }
      }),
    [incident.edges],
  )

  return (
    <div className={cn('w-full overflow-hidden rounded-xl border border-slate-200 bg-slate-50', heightClass)}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        onNodeClick={(_evt, node) => {
          if (onSelectNode && node.data?.raw) {
            onSelectNode(node.data.raw as IncidentNodeData)
          }
        }}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="#CBD5E1" gap={20} size={1} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  )
}
