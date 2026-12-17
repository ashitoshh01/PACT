import React from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { AuthProvider, useAuth } from '@/contexts/AuthContext'
import { Layout } from '@/components/Layout'
import { LoginPage } from '@/features/auth/LoginPage'
import { OnboardingPage } from '@/features/auth/OnboardingPage'
import { ChatWorkspacePage } from '@/features/chat/ChatWorkspacePage'
import { ConnectorsPage } from '@/features/connectors/ConnectorsPage'
import { McpGatewayPage } from '@/features/mcp/McpGatewayPage'
import { AccessPage } from '@/features/access/AccessPage'
import { AutomationsPage } from '@/features/automations/AutomationsPage'
import { TaskDetailPage } from '@/features/tasks/TaskDetailPage'
import { KnowledgeBasesPage } from '@/features/knowledge/KnowledgeBasesPage'
import { KnowledgeBaseDetailPage } from '@/features/knowledge/KnowledgeBaseDetailPage'
import { SecurityCenterPage } from '@/features/security/SecurityCenterPage'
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
  if (!user.role_confirmed && window.location.pathname !== '/onboarding') {
    return <Navigate to="/onboarding" replace />
  }
  return <>{children}</>
}

function PublicOnlyRoute({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth()
  if (loading) return null
  if (user) return <Navigate to={user.role_confirmed ? '/' : '/onboarding'} replace />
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
        path="/onboarding"
        element={
          <ProtectedRoute>
            <OnboardingPage />
          </ProtectedRoute>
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
        <Route index element={<ChatWorkspacePage />} />
        <Route path="c/:conversationId" element={<ChatWorkspacePage />} />
        <Route path="knowledge" element={<KnowledgeBasesPage />} />
        <Route path="knowledge/:kbId" element={<KnowledgeBaseDetailPage />} />
        <Route path="connectors" element={<ConnectorsPage />} />
        <Route path="mcp-gateway" element={<McpGatewayPage />} />
        <Route path="access" element={<AccessPage />} />
        <Route path="automations" element={<AutomationsPage />} />
        <Route path="tasks/:taskId" element={<TaskDetailPage />} />
        <Route path="security" element={<SecurityCenterPage />} />
        <Route path="policies" element={<PoliciesPage />} />
        <Route path="audit" element={<AuditLogsPage />} />
        <Route path="settings" element={<SettingsPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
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
