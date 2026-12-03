import React from 'react'
import { ShieldAlert, ShieldCheck, CheckCircle2, Clock, Ban, AlertTriangle, Loader2 } from 'lucide-react'
import { cn } from '@/lib/utils'

export function Card({
  children,
  className,
}: {
  children: React.ReactNode
  className?: string
}) {
  return (
    <div className={cn('rounded-xl border border-slate-200/90 bg-white shadow-sm', className)}>
      {children}
    </div>
  )
}

export function CardHeader({
  title,
  subtitle,
  action,
  className,
}: {
  title: string
  subtitle?: string
  action?: React.ReactNode
  className?: string
}) {
  return (
    <div className={cn('flex items-start justify-between gap-4 border-b border-slate-100 px-5 py-4', className)}>
      <div>
        <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
        {subtitle && <p className="mt-0.5 text-xs text-slate-500">{subtitle}</p>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  )
}

type ButtonVariant = 'primary' | 'secondary' | 'outline' | 'danger' | 'success' | 'ghost'

export function Button({
  children,
  variant = 'primary',
  size = 'md',
  className,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  size?: 'sm' | 'md' | 'lg'
}) {
  const variants: Record<ButtonVariant, string> = {
    primary: 'bg-[#2563EB] text-white hover:bg-blue-700 shadow-sm',
    secondary: 'bg-[#4F46E5] text-white hover:bg-indigo-700 shadow-sm',
    outline: 'border border-slate-200 bg-white text-slate-700 hover:bg-slate-50',
    danger: 'bg-[#DC2626] text-white hover:bg-red-700 shadow-sm',
    success: 'bg-[#16A34A] text-white hover:bg-green-700 shadow-sm',
    ghost: 'text-slate-600 hover:bg-slate-100 hover:text-slate-900',
  }
  const sizes = {
    sm: 'px-2.5 py-1.5 text-xs',
    md: 'px-3.5 py-2 text-sm',
    lg: 'px-4 py-2.5 text-sm',
  }
  return (
    <button
      className={cn(
        'inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-colors disabled:pointer-events-none disabled:opacity-50',
        variants[variant],
        sizes[size],
        className,
      )}
      {...props}
    >
      {children}
    </button>
  )
}

export function StatusPill({ status }: { status: string }) {
  const norm = status.toUpperCase()
  const styles: Record<string, string> = {
    COMPLETED: 'bg-green-50 text-green-700 border-green-200',
    ALLOW: 'bg-green-50 text-green-700 border-green-200',
    ALLOWED: 'bg-green-50 text-green-700 border-green-200',
    EXECUTED: 'bg-green-50 text-green-700 border-green-200',
    SENT: 'bg-green-50 text-green-700 border-green-200',
    RUNNING: 'bg-blue-50 text-blue-700 border-blue-200',
    PLANNING: 'bg-indigo-50 text-indigo-700 border-indigo-200',
    QUEUED: 'bg-slate-100 text-slate-700 border-slate-200',
    PENDING: 'bg-slate-100 text-slate-600 border-slate-200',
    WAITING_APPROVAL: 'bg-amber-50 text-amber-800 border-amber-200',
    REQUIRE_APPROVAL: 'bg-amber-50 text-amber-800 border-amber-200',
    PARTIALLY_COMPLETED: 'bg-amber-50 text-amber-800 border-amber-200',
    CONTAINED: 'bg-red-50 text-red-700 border-red-200',
    BLOCKED: 'bg-red-50 text-red-700 border-red-200',
    DENY: 'bg-red-50 text-red-700 border-red-200',
    FAILED: 'bg-red-50 text-red-700 border-red-200',
    UNPROTECTED_BREACH: 'bg-red-50 text-red-700 border-red-200',
    EXECUTED_UNPROTECTED: 'bg-red-50 text-red-700 border-red-200',
    BREACHED: 'bg-red-50 text-red-700 border-red-200',
    OPEN: 'bg-amber-50 text-amber-800 border-amber-200',
    MITIGATED: 'bg-blue-50 text-blue-700 border-blue-200',
    SKIPPED: 'bg-slate-100 text-slate-500 border-slate-200',
    CANCELLED: 'bg-slate-100 text-slate-500 border-slate-200',
    WARNING: 'bg-amber-50 text-amber-800 border-amber-200',
    TAINTED: 'bg-amber-50 text-amber-800 border-amber-200',
  }

  const icon =
    norm === 'RUNNING' || norm === 'PLANNING' ? (
      <Loader2 className="h-3 w-3 animate-spin" />
    ) : norm === 'COMPLETED' || norm === 'ALLOW' || norm === 'ALLOWED' || norm === 'EXECUTED' || norm === 'SENT' ? (
      <CheckCircle2 className="h-3 w-3" />
    ) : norm === 'WAITING_APPROVAL' || norm === 'REQUIRE_APPROVAL' || norm === 'WARNING' || norm === 'TAINTED' ? (
      <AlertTriangle className="h-3 w-3" />
    ) : norm === 'BLOCKED' || norm === 'DENY' || norm === 'CONTAINED' || norm === 'BREACHED' || norm === 'EXECUTED_UNPROTECTED' ? (
      <Ban className="h-3 w-3" />
    ) : (
      <Clock className="h-3 w-3" />
    )

  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium',
        styles[norm] || 'bg-slate-100 text-slate-700 border-slate-200',
      )}
    >
      {icon}
      {status.replace(/_/g, ' ')}
    </span>
  )
}

export function SeverityBadge({ severity }: { severity: string }) {
  const s = severity.toLowerCase()
  const cls =
    s === 'critical'
      ? 'bg-red-100 text-red-800 border-red-200'
      : s === 'high'
        ? 'bg-orange-100 text-orange-800 border-orange-200'
        : s === 'medium' || s === 'warning'
          ? 'bg-amber-100 text-amber-800 border-amber-200'
          : 'bg-slate-100 text-slate-700 border-slate-200'
  return (
    <span className={cn('inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide', cls)}>
      {severity}
    </span>
  )
}

export function SensitivityBadge({ sensitivity }: { sensitivity: string }) {
  const s = sensitivity.toLowerCase()
  const cls =
    s === 'highly_confidential'
      ? 'bg-red-50 text-red-700 border-red-200'
      : s === 'restricted'
        ? 'bg-orange-50 text-orange-700 border-orange-200'
        : s === 'confidential'
          ? 'bg-amber-50 text-amber-800 border-amber-200'
          : 'bg-blue-50 text-blue-700 border-blue-200'
  return (
    <span className={cn('inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-medium', cls)}>
      {sensitivity.replace(/_/g, ' ')}
    </span>
  )
}

export function EnvironmentBanner({
  protectedMode,
  compact = false,
}: {
  protectedMode: boolean
  compact?: boolean
}) {
  if (protectedMode) {
    return (
      <div
        className={cn(
          'inline-flex items-center gap-2 rounded-full border border-emerald-200 bg-emerald-50 text-emerald-800',
          compact ? 'px-2.5 py-1 text-xs font-medium' : 'px-3.5 py-1.5 text-xs font-semibold',
        )}
      >
        <ShieldCheck className="h-4 w-4 text-[#16A34A]" />
        <span>PACT Protection Active</span>
      </div>
    )
  }
  return (
    <div
      className={cn(
        'inline-flex items-center gap-2 rounded-full border border-amber-300 bg-amber-50 text-amber-900',
        compact ? 'px-2.5 py-1 text-xs font-medium' : 'px-3.5 py-1.5 text-xs font-semibold',
      )}
    >
      <ShieldAlert className="h-4 w-4 text-[#F59E0B]" />
      <span>Unprotected Simulation — Gateway Disabled</span>
    </div>
  )
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon: React.ReactNode
  title: string
  description: string
  action?: React.ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-white px-6 py-12 text-center">
      <div className="mb-3 rounded-full bg-slate-100 p-3 text-slate-500">{icon}</div>
      <h4 className="text-sm font-semibold text-slate-900">{title}</h4>
      <p className="mt-1 max-w-md text-xs text-slate-500">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}
