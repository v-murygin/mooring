import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'

const mermaid = vi.hoisted(() => ({ initialize: vi.fn(), render: vi.fn() }))
vi.mock('mermaid', () => ({ default: mermaid }))

import { MAX_DIAGRAM_CHARS, MermaidBlock } from './MermaidBlock'

const SOURCE = <pre data-testid="source">graph TD</pre>

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  document.documentElement.classList.remove('dark')
})

describe('MermaidBlock', () => {
  it('a valid block inserts the sanitized SVG, strict and themed', async () => {
    mermaid.render.mockResolvedValue({ svg: '<svg id="d1"><g><text>A to B</text></g></svg>' })
    render(<MermaidBlock code="graph TD; A-->B" source={SOURCE} />)
    const card = await screen.findByRole('img', { name: 'Diagram' })
    expect(card.querySelector('svg text')?.textContent).toBe('A to B')
    expect(screen.queryByTestId('source')).toBeNull()
    expect(mermaid.initialize).toHaveBeenCalledWith(expect.objectContaining({
      startOnLoad: false, securityLevel: 'strict', htmlLabels: false, flowchart: { htmlLabels: false },
      maxTextSize: 20000, maxEdges: 500, theme: 'neutral',
    }))
    expect(mermaid.render).toHaveBeenCalledWith(expect.stringMatching(/^wm-mermaid-\d+$/), 'graph TD; A-->B')
  })

  it('strips script, onload, foreignObject and links from the returned SVG', async () => {
    mermaid.render.mockResolvedValue({
      svg: '<svg onload="alert(1)"><script>alert(2)</script><foreignObject><div>html</div></foreignObject>'
        + '<a href="javascript:alert(3)"><text>link</text></a><use xlink:href="#x"/><rect width="5" height="5"/>'
        // What the svg profile alone keeps and FORBID_ATTR strips: links and images off the panel.
        + '<a href="https://evil.example/x"><text>out</text></a><a xlink:href="https://evil.example/y"><text>out</text></a>'
        + '<image href="https://evil.example/i.png" width="5" height="5"/></svg>',
    })
    render(<MermaidBlock code="graph TD; X-->Y" source={SOURCE} />)
    const card = await screen.findByRole('img', { name: 'Diagram' })
    const html = card.innerHTML
    expect(html).toContain('<rect')
    expect(html).not.toMatch(/onload|<script|foreignObject|href|alert|evil\.example/i)
  })

  it('a diagram stops shrinking at 60% of its natural width, so a wide one scrolls', async () => {
    mermaid.render.mockResolvedValue({ svg: '<svg width="100%" style="max-width: 812px;" viewBox="0 0 812 200"><rect width="5" height="5"/></svg>' })
    render(<MermaidBlock code="graph LR; W-->V" source={SOURCE} />)
    const svg = (await screen.findByRole('img', { name: 'Diagram' })).querySelector('svg')!
    expect(svg.style.maxWidth).toBe('812px')
    expect(svg.style.minWidth).toBe('487px')
  })

  it('draws one diagram at a time', async () => {
    const pending: ((v: { svg: string }) => void)[] = []
    mermaid.render.mockImplementation(() => new Promise((resolve) => { pending.push(resolve) }))
    render(<><MermaidBlock code="graph TD; Q1-->Q2" source={SOURCE} /><MermaidBlock code="graph TD; Q3-->Q4" source={SOURCE} /></>)
    await vi.waitFor(() => expect(mermaid.render).toHaveBeenCalledTimes(1))
    await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
    expect(mermaid.render).toHaveBeenCalledTimes(1)
    await act(async () => { pending[0]({ svg: '<svg><text>first</text></svg>' }) })
    await vi.waitFor(() => expect(mermaid.render).toHaveBeenCalledTimes(2))
    await act(async () => { pending[1]({ svg: '<svg><text>second</text></svg>' }) })
    expect(await screen.findAllByRole('img', { name: 'Diagram' })).toHaveLength(2)
  })

  it('a failed load is not remembered: the next mount draws', async () => {
    // Everything before mermaid.render (the chunk imports, initialize) is one path.
    mermaid.initialize.mockImplementationOnce(() => { throw new Error('chunk failed') })
    mermaid.render.mockResolvedValue({ svg: '<svg><text>back</text></svg>' })
    const first = render(<MermaidBlock code="graph TD; L1-->L2" source={SOURCE} />)
    expect(await screen.findByText('Could not draw this diagram')).toBeInTheDocument()
    expect(mermaid.render).not.toHaveBeenCalled()
    first.unmount()
    render(<MermaidBlock code="graph TD; L1-->L2" source={SOURCE} />)
    const card = await screen.findByRole('img', { name: 'Diagram' })
    expect(card.querySelector('svg text')?.textContent).toBe('back')
  })

  it('a render error shows the code and a note', async () => {
    mermaid.render.mockRejectedValue(new Error('Parse error on line 1'))
    render(<MermaidBlock code="graph ???" source={SOURCE} />)
    expect(await screen.findByText('Could not draw this diagram')).toBeInTheDocument()
    expect(screen.getByTestId('source')).toBeInTheDocument()
    expect(screen.queryByRole('img')).toBeNull()
  })

  it('over 20,000 characters never calls render', async () => {
    const code = 'graph TD\n' + 'A-->B\n'.repeat(MAX_DIAGRAM_CHARS / 6 + 1)
    expect(code.length).toBeGreaterThan(MAX_DIAGRAM_CHARS)
    render(<MermaidBlock code={code} source={SOURCE} />)
    expect(screen.getByText('Diagram too large to draw')).toBeInTheDocument()
    expect(screen.getByTestId('source')).toBeInTheDocument()
    await act(async () => { await Promise.resolve() })
    expect(mermaid.render).not.toHaveBeenCalled()
  })

  it('"Show source" toggles the code', async () => {
    mermaid.render.mockResolvedValue({ svg: '<svg><text>S</text></svg>' })
    render(<MermaidBlock code="graph TD; S-->T" source={SOURCE} />)
    await screen.findByRole('img', { name: 'Diagram' })
    const toggle = screen.getByRole('button', { name: 'Show source' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(screen.getByTestId('source')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Hide source' }))
    expect(screen.queryByTestId('source')).toBeNull()
  })

  it('redraws dark on a theme change, and draws a known diagram once', async () => {
    mermaid.render.mockResolvedValue({ svg: '<svg><text>T</text></svg>' })
    const { unmount } = render(<MermaidBlock code="graph TD; P-->Q" source={SOURCE} />)
    await screen.findByRole('img', { name: 'Diagram' })
    await act(async () => { document.documentElement.classList.add('dark') })
    await vi.waitFor(() => expect(mermaid.render).toHaveBeenCalledTimes(2))
    expect(mermaid.initialize).toHaveBeenLastCalledWith(expect.objectContaining({ theme: 'dark' }))
    unmount()
    render(<MermaidBlock code="graph TD; P-->Q" source={SOURCE} />)
    await screen.findByRole('img', { name: 'Diagram' })
    expect(mermaid.render).toHaveBeenCalledTimes(2)
  })
})
