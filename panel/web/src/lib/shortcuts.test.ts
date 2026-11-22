import { afterEach, describe, expect, it } from 'vitest'
import { createElement } from 'react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import { adjacentSession, isTypingTarget, setPaletteOpen, shortcutOf, useShortcuts, usePaletteOpen } from './shortcuts'

function Probe() {
  useShortcuts()
  const { pathname } = useLocation()
  const open = usePaletteOpen()
  return createElement('output', null, `${pathname}|${open ? 'open' : 'shut'}`)
}

function mount(path: string, body: string) {
  document.body.insertAdjacentHTML('beforeend', `<div id="host">${body}</div>`)
  return render(createElement(MemoryRouter, { initialEntries: [path] }, createElement(Probe)))
}

const rows = [1, 2, 3].map((n) => `<li data-state="idle"><a href="/sessions/${n}">s${n}</a></li>`).join('')

afterEach(() => {
  cleanup()
  document.getElementById('host')?.remove()
  setPaletteOpen(false)
})

describe('isTypingTarget', () => {
  it('a field, an editable element and the terminal are typing; a button is not', () => {
    document.body.innerHTML = '<textarea id="t"></textarea><div contenteditable="true"><b id="c"></b></div><div class="xterm"><i id="x"></i></div><button id="b"></button><select id="s"></select>'
    const el = (id: string) => document.getElementById(id)
    expect(isTypingTarget(el('t'))).toBe(true)
    expect(isTypingTarget(el('c'))).toBe(true)
    expect(isTypingTarget(el('x'))).toBe(true)
    expect(isTypingTarget(el('s'))).toBe(true)
    expect(isTypingTarget(el('b'))).toBe(false)
    expect(isTypingTarget(null)).toBe(false)
    document.body.innerHTML = ''
  })
})

describe('shortcutOf', () => {
  it('reads the keys of spec P7', () => {
    const k = (init: KeyboardEventInit) => shortcutOf(new KeyboardEvent('keydown', init))
    expect(k({ key: 'k', metaKey: true })).toBe('palette')
    expect(k({ key: 'K', ctrlKey: true })).toBe('palette')
    expect(k({ key: 'n' })).toBe('new')
    expect(k({ key: '/' })).toBe('search')
    expect(k({ key: '?', shiftKey: true })).toBe('help')
    expect(k({ key: 'ArrowUp', altKey: true })).toBe('prev')
    expect(k({ key: 'ArrowDown', altKey: true })).toBe('next')
    expect(k({ key: 'n', ctrlKey: true })).toBeNull()
    expect(k({ key: 'x' })).toBeNull()
  })
})

describe('adjacentSession', () => {
  it('reads the list as drawn, ignoring links that are not rows', () => {
    document.body.innerHTML = `<a href="/sessions/9">forked from</a><ul>${rows}</ul>`
    expect(adjacentSession('/sessions/2', 1)).toBe('/sessions/3')
    expect(adjacentSession('/sessions/2', -1)).toBe('/sessions/1')
    expect(adjacentSession('/sessions/3', 1)).toBeNull()
    expect(adjacentSession('/new', 1)).toBe('/sessions/1')
    expect(adjacentSession('/new', -1)).toBe('/sessions/3')
    document.body.innerHTML = ''
  })
})

describe('useShortcuts', () => {
  it('N opens a new session, but not while typing in a textarea', () => {
    mount('/', '<textarea id="box"></textarea>')
    const box = document.getElementById('box')!
    box.focus()
    fireEvent.keyDown(box, { key: 'n' })
    expect(screen.getByRole('status').textContent).toBe('/|shut')
    box.blur()
    fireEvent.keyDown(document.body, { key: 'n' })
    expect(screen.getByRole('status').textContent).toBe('/new|shut')
  })

  it('mod+K works in a textarea and toggles the palette', () => {
    mount('/', '<textarea id="box"></textarea>')
    const box = document.getElementById('box')!
    box.focus()
    fireEvent.keyDown(box, { key: 'k', metaKey: true })
    expect(screen.getByRole('status').textContent).toBe('/|open')
    fireEvent.keyDown(box, { key: 'k', metaKey: true })
    expect(screen.getByRole('status').textContent).toBe('/|shut')
  })

  it('Alt+Down moves to the next row, Alt+Up to the previous', () => {
    mount('/sessions/2', `<ul>${rows}</ul>`)
    fireEvent.keyDown(document.body, { key: 'ArrowDown', altKey: true })
    expect(screen.getByRole('status').textContent).toBe('/sessions/3|shut')
    fireEvent.keyDown(document.body, { key: 'ArrowUp', altKey: true })
    expect(screen.getByRole('status').textContent).toBe('/sessions/2|shut')
  })

  it('/ focuses #sessions-search from 768', () => {
    mount('/', '<input id="sessions-search" />')
    fireEvent.keyDown(document.body, { key: '/' })
    expect(document.activeElement?.id).toBe('sessions-search')
  })

  it('a key does nothing under an open dialog', () => {
    mount('/', '<div role="dialog"></div>')
    fireEvent.keyDown(document.body, { key: 'n' })
    expect(screen.getByRole('status').textContent).toBe('/|shut')
  })
})
