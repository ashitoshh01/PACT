import React from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { AuthProvider, useAuth } from '@/contexts/AuthContext'
import { Layout } from '@/components/Layout'
import { LoginPage } from '@/features/auth/LoginPage'
import { OverviewPage } from '@/features/dashboard/OverviewPage'
import { AgentWorkspacePage } from '@/features/agent/AgentWorkspacePage'
import { TasksListPage } from '@/features/tasks/TasksListPage'
import { TaskDetailPage } from '@/features/tasks/TaskDetailPage'
import { ActivityOutboxPage } from '@/features/activity/ActivityOutboxPage'
import { SecurityCenterPage } from '@/features/security/SecurityCenterPage'
import { AttackExplorerPage } from '@/features/incidents/AttackExplorerPage'
import { RedteamLabPage } from '@/features/redteam/RedteamLabPage'
import { PoliciesPage } from '@/features/security/PoliciesPage'
import { AuditLogsPage } from '@/features/security/AuditLogsPage'
import { SettingsPage } from '@/features/settings/SettingsPage'

function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth()
  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#F8FAFC] text-sm text-slate-500">
        Loading PACT workspace...
      </div>
    )
  }
  if (!user) {
    return <Navigate to="/login" replace />
  }
  return <>{children}</>
}

function PublicOnlyRoute({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth()
  if (loading) return null
  if (user) return <Navigate to="/overview" replace />
  return <>{children}</>
}

export function AppRoutes() {
  return (
    <Routes>
      <Route
        path="/login"
        element={
          <PublicOnlyRoute>
            <LoginPage />
          </PublicOnlyRoute>
        }
      />
      <Route
        path="/"
        element={
          <ProtectedRoute>
            <Layout />
          </ProtectedRoute>
        }
      >
        <Route index element={<Navigate to="/overview" replace />} />
        <Route path="overview" element={<OverviewPage />} />
        <Route path="workspace" element={<AgentWorkspacePage />} />
        <Route path="tasks" element={<TasksListPage />} />
        <Route path="tasks/:taskId" element={<TaskDetailPage />} />
        <Route path="activity" element={<ActivityOutboxPage />} />
        <Route path="security" element={<SecurityCenterPage />} />
        <Route path="attacks" element={<AttackExplorerPage />} />
        <Route path="redteam" element={<RedteamLabPage />} />
        <Route path="policies" element={<PoliciesPage />} />
        <Route path="audit" element={<AuditLogsPage />} />
        <Route path="settings" element={<SettingsPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/overview" replace />} />
    </Routes>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  )
}
