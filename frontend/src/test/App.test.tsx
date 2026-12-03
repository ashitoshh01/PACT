import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { LoginPage } from '@/features/auth/LoginPage'
import { EnvironmentBanner, StatusPill } from '@/components/ui/primitives'

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({
    login: vi.fn(),
    register: vi.fn(),
  }),
}))

describe('PACT UI Components', () => {
  it('renders both demo account cards and enforces protected-only registration notice', () => {
    render(
      <MemoryRouter>
        <LoginPage />
      </MemoryRouter>,
    )

    expect(screen.getByText('normal.demo@pact.local', { exact: false })).toBeInTheDocument()
    expect(screen.getByText('secure.demo@pact.local', { exact: false })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Create Protected Account/i }))
    expect(
      screen.getByText(/Public registration always provisions a/i),
    ).toBeInTheDocument()
  })

  it('displays correct environment banners and status pills', () => {
    const { rerender } = render(<EnvironmentBanner protectedMode={true} />)
    expect(screen.getByText('PACT Protection Active')).toBeInTheDocument()

    rerender(<EnvironmentBanner protectedMode={false} />)
    expect(screen.getByText(/Unprotected Simulation/i)).toBeInTheDocument()

    render(<StatusPill status="BLOCKED" />)
    expect(screen.getByText('BLOCKED')).toBeInTheDocument()
  })
})
