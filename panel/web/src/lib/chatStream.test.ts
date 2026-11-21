import { describe, expect, it, vi } from 'vitest'
import { ChatStream } from './chatStream'

const MAIN = { main: 's1' }
const SUB = { subagent: 'a1', tool_use_id: 't1', agent_type: 'general-purpose' }
const e = (start: number, end: number) => ({ start, end, line: `{"type":"user","uuid":"u${start}"}` })

describe('ChatStream', () => {
  it('a gap triggers a re-attach with since', () => {
    const resume = vi.fn()
    const s = new ChatStream({ resume, now: () => 0 })
    s.push({ file: MAIN, entries: [e(0, 10), e(10, 20)] })
    s.push({ file: MAIN, entries: [e(30, 40)] })
    expect(resume).toHaveBeenCalledWith({ 'main:s1': 20 })
    expect(s.entries().map((x) => x.start)).toEqual([0, 10])
  })

  it('duplicates after re-attach are dropped', () => {
    const s = new ChatStream({ resume: vi.fn() })
    s.push({ file: MAIN, entries: [e(0, 10), e(10, 20)] })
    s.push({ file: MAIN, entries: [e(10, 20), e(20, 30)] })
    expect(s.entries().map((x) => x.start)).toEqual([0, 10, 20])
    expect(s.since()).toEqual({ 'main:s1': 30 })
  })

  it('the first entry of a file is accepted at any start', () => {
    const resume = vi.fn()
    const s = new ChatStream({ resume })
    expect(s.since()).toEqual({})
    // A replay of the last entries starts mid-file.
    s.push({ file: MAIN, entries: [e(5000, 5100), e(5100, 5200)] })
    expect(resume).not.toHaveBeenCalled()
    expect(s.entries().map((x) => x.start)).toEqual([5000, 5100])
    expect(s.entries()[0].file).toEqual(MAIN)
    expect(s.since()).toEqual({ 'main:s1': 5200 })
  })

  it('a gap drops the rest of the frame for that file', () => {
    const resume = vi.fn()
    const s = new ChatStream({ resume, now: () => 0 })
    s.push({ file: MAIN, entries: [e(0, 10)] })
    s.push({ file: MAIN, entries: [e(10, 20), e(30, 40), e(40, 50)] })
    expect(s.entries().map((x) => x.start)).toEqual([0, 10])
    expect(resume).toHaveBeenCalledOnce()
    expect(resume).toHaveBeenCalledWith({ 'main:s1': 20 })
  })

  it('resume is asked at most once per 2 seconds while gapped', () => {
    const resume = vi.fn()
    let t = 0
    const s = new ChatStream({ resume, now: () => t })
    s.push({ file: MAIN, entries: [e(0, 10)] })
    s.push({ file: MAIN, entries: [e(20, 30)] })
    expect(resume).toHaveBeenCalledTimes(1)
    t = 1999
    s.push({ file: MAIN, entries: [e(30, 40)] })
    expect(resume).toHaveBeenCalledTimes(1)
    t = 2000
    s.push({ file: MAIN, entries: [e(40, 50)] })
    expect(resume).toHaveBeenCalledTimes(2)
    expect(resume).toHaveBeenLastCalledWith({ 'main:s1': 10 })
    // The replay closes the gap: the stream goes on from where it stopped.
    t = 2100
    s.push({ file: MAIN, entries: [e(10, 20), e(20, 30), e(30, 40), e(40, 50)] })
    expect(s.entries().map((x) => x.start)).toEqual([0, 10, 20, 30, 40])
    expect(resume).toHaveBeenCalledTimes(2)
  })

  it('files are independent', () => {
    const resume = vi.fn()
    const s = new ChatStream({ resume, now: () => 0 })
    s.push({ file: MAIN, entries: [e(0, 10)] })
    s.push({ file: SUB, entries: [e(0, 7)] })
    s.push({ file: SUB, entries: [e(50, 60)] })
    s.push({ file: MAIN, entries: [e(10, 20)] })
    expect(resume).toHaveBeenCalledWith({ 'main:s1': 10, 'subagent:a1': 7 })
    expect(s.entries().filter((x) => 'main' in x.file).map((x) => x.start)).toEqual([0, 10])
    expect(s.entries().filter((x) => 'subagent' in x.file).map((x) => x.start)).toEqual([0])
    expect(s.since()).toEqual({ 'main:s1': 20, 'subagent:a1': 7 })
  })

  it('entries keep their identity and only grow', () => {
    // The chat view keys its rebuild on the count and H3's parse cache on the objects.
    const s = new ChatStream({ resume: vi.fn() })
    s.push({ file: MAIN, entries: [e(0, 10)] })
    const first = s.entries()[0]
    s.push({ file: MAIN, entries: [e(0, 10)] })
    expect(s.entries()).toHaveLength(1)
    s.push({ file: MAIN, entries: [e(10, 20)] })
    expect(s.entries()[0]).toBe(first)
    expect(s.entries()).toHaveLength(2)
  })
})
