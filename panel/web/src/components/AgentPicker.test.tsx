import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { AgentPicker } from './AgentPicker'

const entry = (agent: string, signed_in: boolean | null, capabilities: Record<string, boolean> = {}) => ({
  agent, version: '1.0.0', signed_in, default_model: null, models: [], modes: ['ask'], capabilities,
  min_version: null, below_min: false,
})
const machine = { id: 4, name: 'studio', agents: [entry('claude', true), entry('codex', false)] }

afterEach(cleanup)

describe('AgentPicker', () => {
  it("lists the Mac's agents by name and says which is picked", () => {
    const onChange = vi.fn()
    render(<MemoryRouter><AgentPicker machine={machine} value="claude" onChange={onChange} /></MemoryRouter>)
    const radios = screen.getAllByRole('radio')
    expect(radios.map((r) => r.textContent)).toEqual(['Claude', 'Codex'])
    expect(screen.getByRole('radiogroup', { name: 'Agent' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Claude' })).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(screen.getByRole('radio', { name: 'Claude' }))
    expect(onChange).not.toHaveBeenCalled()
  })

  it('disables a signed-out agent, with the line that signs it in, linked to the shell', () => {
    const onChange = vi.fn()
    render(<MemoryRouter><AgentPicker machine={machine} value="claude" onChange={onChange} /></MemoryRouter>)
    const codex = screen.getByRole('radio', { name: 'Codex' })
    expect(codex).toBeDisabled()
    fireEvent.click(codex)
    expect(onChange).not.toHaveBeenCalled()
    expect(screen.getByText(/Codex: Sign in on studio first/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'codex login' })).toHaveAttribute('href', '/machines/4/shell')
  })

  it('disables an agent that is off on the Mac, with where to turn it on', () => {
    const off = { ...entry('hermes', true), enabled: false }
    const goose = { ...entry('goose', true), enabled: false, custom: true, label: 'Goose' }
    render(<MemoryRouter><AgentPicker machine={{ ...machine, agents: [entry('claude', true), off, goose] }}
      value="claude" onChange={() => {}} /></MemoryRouter>)
    expect(screen.getByRole('radio', { name: 'Hermes' })).toBeDisabled()
    expect(screen.getByText("Hermes is off on studio - turn it on in Mooring's Agents settings")).toBeInTheDocument()
    // an agent the owner added goes by its label, and warns it runs commands unasked
    expect(screen.getByRole('radio', { name: 'Goose' }))
      .toHaveAttribute('title', 'Goose runs shell commands without asking, in every mode')
    expect(screen.getByText("Goose is off on studio - turn it on in Mooring's Agents settings")).toBeInTheDocument()
    expect(screen.queryByText(/Sign in on/)).toBeNull()
  })

  it('disables an agent older than its minimum version, with the line that says to update it', () => {
    const old = { ...entry('hermes', false), version: '0.20.0', min_version: '0.23.4', below_min: true }
    render(<MemoryRouter><AgentPicker machine={{ ...machine, agents: [entry('claude', true), old] }} value="claude" onChange={() => {}} /></MemoryRouter>)
    expect(screen.getByRole('radio', { name: 'Hermes' })).toBeDisabled()
    expect(screen.getByText('Update Hermes on studio - it needs 0.23.4 or later')).toBeInTheDocument()
    expect(screen.queryByText(/Sign in on/)).toBeNull()
  })

  it('picks a signed-in agent, and one whose sign-in is not known', () => {
    const onChange = vi.fn()
    const both = { ...machine, agents: [entry('claude', true), entry('hermes', null)] }
    render(<MemoryRouter><AgentPicker machine={both} value="claude" onChange={onChange} /></MemoryRouter>)
    fireEvent.click(screen.getByRole('radio', { name: 'Hermes' }))
    expect(onChange).toHaveBeenCalledWith('hermes')
    expect(screen.queryByText(/Sign in on/)).toBeNull()
  })

  it('a fixed agent is shown alone and cannot change', () => {
    render(<MemoryRouter><AgentPicker machine={machine} value="codex" onChange={() => {}} fixed /></MemoryRouter>)
    expect(screen.getAllByRole('radio').map((r) => r.textContent)).toEqual(['Codex'])
  })

  it('marks an agent whose capabilities say it does not gate commands, by the flag alone', () => {
    const agents = [entry('claude', true, { gates_commands: true }), entry('newcomer', true, { gates_commands: false })]
    render(<MemoryRouter><AgentPicker machine={{ ...machine, agents }} value="claude" onChange={() => {}} /></MemoryRouter>)
    expect(screen.getByRole('radio', { name: 'newcomer' }))
      .toHaveAccessibleDescription('newcomer runs shell commands without asking, in every mode')
    expect(screen.getByRole('radio', { name: 'Claude' })).not.toHaveAccessibleDescription()
  })
})
