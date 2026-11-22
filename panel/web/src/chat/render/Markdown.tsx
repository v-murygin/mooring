import { useEffect, useState } from 'react'
import type * as React from 'react'
import { Check, Copy } from 'lucide-react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { PrismLight as SyntaxHighlighter } from 'react-syntax-highlighter'
import bash from 'react-syntax-highlighter/dist/esm/languages/prism/bash'
import diff from 'react-syntax-highlighter/dist/esm/languages/prism/diff'
import javascript from 'react-syntax-highlighter/dist/esm/languages/prism/javascript'
import json from 'react-syntax-highlighter/dist/esm/languages/prism/json'
import markdown from 'react-syntax-highlighter/dist/esm/languages/prism/markdown'
import python from 'react-syntax-highlighter/dist/esm/languages/prism/python'
import sql from 'react-syntax-highlighter/dist/esm/languages/prism/sql'
import swift from 'react-syntax-highlighter/dist/esm/languages/prism/swift'
import tsx from 'react-syntax-highlighter/dist/esm/languages/prism/tsx'
import typescript from 'react-syntax-highlighter/dist/esm/languages/prism/typescript'
import yaml from 'react-syntax-highlighter/dist/esm/languages/prism/yaml'

import { MermaidBlock } from '@/components/MermaidBlock'
import { Button } from '@/components/ui/button'
import { copyText } from '@/lib/clipboard'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

/* The light build: only these grammars are bundled. A fence in any other
   language renders as plain monospace text. */
SyntaxHighlighter.registerLanguage('typescript', typescript)
SyntaxHighlighter.registerLanguage('tsx', tsx)
SyntaxHighlighter.registerLanguage('javascript', javascript)
SyntaxHighlighter.registerLanguage('json', json)
SyntaxHighlighter.registerLanguage('python', python)
SyntaxHighlighter.registerLanguage('bash', bash)
SyntaxHighlighter.registerLanguage('swift', swift)
SyntaxHighlighter.registerLanguage('sql', sql)
SyntaxHighlighter.registerLanguage('diff', diff)
SyntaxHighlighter.registerLanguage('yaml', yaml)
SyntaxHighlighter.registerLanguage('markdown', markdown)
for (const [alias, grammar] of [
  ['ts', typescript], ['js', javascript], ['jsx', tsx], ['py', python], ['sh', bash],
  ['shell', bash], ['zsh', bash], ['yml', yaml], ['md', markdown],
] as const) {
  SyntaxHighlighter.registerLanguage(alias, grammar)
}

/* The syntax theme, written from the panel's `--syn-*` tokens (Happy's
   theme.ts `syntax*`, held to 4.5:1 on the well where every code block sits)
   so a block follows the light and dark themes. Punctuation and operators are
   the code's default ink; comments are italic. A diff fence's added and
   removed lines take `--syn-inserted` / `--syn-deleted`, the good and bad hues
   held to the same 4.5:1 on the well (the bad red is not, in dark) - the `+`
   and `-` signs carry the same meaning in text. */
const hue = (token: string): React.CSSProperties => ({ color: `hsl(var(--${token}))` })
const SYNTAX: Record<string, React.CSSProperties> = {
  'pre[class*="language-"]': { margin: 0, background: 'transparent', ...hue('syn-default') },
  'code[class*="language-"]': { fontFamily: 'inherit', background: 'transparent', ...hue('syn-default') },
  comment: { ...hue('syn-comment'), fontStyle: 'italic' },
  prolog: { ...hue('syn-comment'), fontStyle: 'italic' },
  doctype: { ...hue('syn-comment'), fontStyle: 'italic' },
  cdata: { ...hue('syn-comment'), fontStyle: 'italic' },
  punctuation: hue('syn-default'),
  operator: hue('syn-default'),
  entity: hue('syn-default'),
  url: hue('syn-string'),
  keyword: hue('syn-keyword'),
  atrule: hue('syn-keyword'),
  tag: hue('syn-keyword'),
  builtin: hue('syn-keyword'),
  string: hue('syn-string'),
  char: hue('syn-string'),
  'attr-value': hue('syn-string'),
  regex: hue('syn-string'),
  'template-string': hue('syn-string'),
  number: hue('syn-number'),
  boolean: hue('syn-number'),
  constant: hue('syn-number'),
  symbol: hue('syn-number'),
  function: hue('syn-function'),
  'class-name': hue('syn-function'),
  inserted: hue('syn-inserted'),
  deleted: hue('syn-deleted'),
  important: { fontWeight: 600 },
  bold: { fontWeight: 600 },
  italic: { fontStyle: 'italic' },
}

/** Line numbers repeat what the reader can count: muted, never selected. */
const LINE_NUMBER: React.CSSProperties = { ...hue('muted-foreground'), minWidth: '2.5em', paddingRight: '1em' }

/** The block's Copy key: 32px, 44px under a coarse pointer, and a tick for a
 *  moment once the text is on the clipboard. A refused clipboard is said
 *  beside the key and stays until the next press, as every Copy key does. */
function CopyCode({ code }: { code: string }) {
  const [state, setState] = useState<'ready' | 'copied' | 'refused'>('ready')
  useEffect(() => {
    if (state !== 'copied') return
    const id = window.setTimeout(() => setState('ready'), 1500)
    return () => window.clearTimeout(id)
  }, [state])
  const Icon = state === 'copied' ? Check : Copy
  return (
    <>
      {state === 'refused' && (
        <span role="alert" className={cn('text-meta', toneText.warn)}>Not copied</span>
      )}
      <Button
        type="button"
        variant="ghost"
        size="icon"
        aria-label={state === 'copied' ? 'Copied' : 'Copy code'}
        className="size-8 text-muted-foreground hover:bg-border hover:text-foreground coarse:size-11"
        onClick={() => { void copyText(code).then((ok) => setState(ok ? 'copied' : 'refused')) }}
      >
        <Icon aria-hidden="true" strokeWidth={1.75} />
      </Button>
    </>
  )
}

/** A highlighted block of code in a well, under a header with its `label` (a
 *  fence's language, a file's path) and a Copy key. `language` is a fence name
 *  (`ts`, `python`, ...); an unknown one renders as plain text. It scrolls
 *  inside its own box; the page never scrolls sideways. */
export function CodeBlock({ code, language, startingLineNumber, label }: {
  code: string
  language?: string
  startingLineNumber?: number
  label?: React.ReactNode
}) {
  return (
    <div className="min-w-0 overflow-hidden rounded-md bg-well">
      <div className="flex min-h-8 items-center gap-2 pl-3 pr-1 coarse:min-h-11">
        <span className="min-w-0 flex-1 truncate text-caption text-muted-foreground">{label ?? language ?? 'text'}</span>
        <CopyCode code={code} />
      </div>
      <SyntaxHighlighter
        language={language}
        style={SYNTAX}
        PreTag="div"
        className="max-h-96 overflow-auto px-3 pb-3 font-mono text-meta"
        showLineNumbers={startingLineNumber !== undefined}
        startingLineNumber={startingLineNumber}
        lineNumberStyle={LINE_NUMBER}
      >
        {code}
      </SyntaxHighlighter>
    </div>
  )
}

/* Headings stop at h3: a screen has one h1, emitted by its PageHeader, and
   prose from the transcript must not add another. Running text keeps a
   68ch measure; code and tables take the whole column. */
const PROSE = 'max-w-[68ch]'

const heading = (size: string) =>
  function Heading({ children }: { children?: React.ReactNode }) {
    return <h3 className={`${PROSE} ${size} font-semibold text-balance`}>{children}</h3>
  }

const components: Components = {
  h1: heading('text-lead'),
  h2: heading('text-lead'),
  h3: heading('text-body'),
  h4: heading('text-body'),
  h5: heading('text-body'),
  h6: heading('text-body'),
  p: ({ children }) => <p className={`${PROSE} break-words`}>{children}</p>,
  ul: ({ children }) => <ul className={`${PROSE} list-disc space-y-1 pl-5`}>{children}</ul>,
  ol: ({ children }) => <ol className={`${PROSE} list-decimal space-y-1 pl-5`}>{children}</ol>,
  blockquote: ({ children }) => (
    <blockquote className={`${PROSE} border-l-2 border-border-strong pl-3 text-muted-foreground`}>{children}</blockquote>
  ),
  a: ({ href, children }) => (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="break-words text-foreground underline decoration-border-strong underline-offset-2 hover:decoration-foreground"
    >
      {children}
    </a>
  ),
  table: ({ children }) => (
    <div className="min-w-0 overflow-x-auto rounded-md bg-well">
      <table className="w-full border-collapse text-meta">{children}</table>
    </div>
  ),
  th: ({ children }) => <th className="border-b border-border px-3 py-1.5 text-left font-semibold">{children}</th>,
  td: ({ children }) => <td className="border-b border-border px-3 py-1.5 align-top">{children}</td>,
  // A fenced block arrives as <pre><code class="language-x">; CodeBlock draws
  // its own box, so the outer <pre> is dropped.
  pre: ({ children }) => <>{children}</>,
  code: ({ className, children }) => {
    const text = String(children ?? '')
    const fence = /language-([\w-]+)/.exec(className ?? '')
    if (fence || text.includes('\n')) {
      const code = text.replace(/\n$/, '')
      const block = <CodeBlock code={code} language={fence?.[1]} />
      // A ```mermaid fence is a diagram, with this same block as its source.
      return fence?.[1] === 'mermaid' ? <MermaidBlock code={code} source={block} /> : block
    }
    return <code className="rounded-sm bg-well px-1 font-mono text-[0.875em]">{children}</code>
  },
}

/** Agent prose: GitHub-flavoured markdown with highlighted code. Raw HTML in
 *  the text is never rendered (react-markdown's default, and no rehype-raw). */
export function Markdown({ text }: { text: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-3 break-words text-prose text-pretty">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  )
}
