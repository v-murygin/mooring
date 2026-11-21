import type * as React from 'react'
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

/* The highlighter emits Prism's `token <kind>` classes instead of inline
   colours, and this box styles them from the panel's own tokens - so a code
   block follows the light and dark themes and adds no hue to the status scale:
   emphasis is weight and the muted foreground, nothing else.
   It scrolls inside its own box; the page never scrolls sideways. */
const CODE_BOX =
  'max-h-96 overflow-auto rounded-md border border-border bg-well p-2 font-mono text-meta ' +
  '[&_.token.comment]:italic [&_.token.comment]:text-muted-foreground ' +
  '[&_.token.prolog]:text-muted-foreground [&_.token.punctuation]:text-muted-foreground ' +
  '[&_.token.keyword]:font-semibold [&_.token.builtin]:font-semibold ' +
  '[&_.token.boolean]:font-semibold [&_.token.important]:font-semibold ' +
  '[&_.token.deleted]:line-through [&_.token.inserted]:font-semibold'

/** A highlighted block of code. `language` is a fence name (`ts`, `python`,
 *  ...); an unknown one renders as plain text. */
export function CodeBlock({ code, language, startingLineNumber }: {
  code: string
  language?: string
  startingLineNumber?: number
}) {
  return (
    <SyntaxHighlighter
      language={language}
      useInlineStyles={false}
      PreTag="div"
      className={CODE_BOX}
      showLineNumbers={startingLineNumber !== undefined}
      startingLineNumber={startingLineNumber}
    >
      {code}
    </SyntaxHighlighter>
  )
}

/* Headings stop at h3: a screen has one h1, emitted by its PageHeader, and
   prose from the transcript must not add another. */
const heading = (size: string) =>
  function Heading({ children }: { children?: React.ReactNode }) {
    return <h3 className={`${size} font-semibold`}>{children}</h3>
  }

const components: Components = {
  h1: heading('text-lead'),
  h2: heading('text-lead'),
  h3: heading('text-body'),
  h4: heading('text-body'),
  h5: heading('text-body'),
  h6: heading('text-body'),
  p: ({ children }) => <p className="break-words">{children}</p>,
  ul: ({ children }) => <ul className="list-disc space-y-1 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="list-decimal space-y-1 pl-5">{children}</ol>,
  blockquote: ({ children }) => (
    <blockquote className="border-l-2 border-border-strong pl-3 text-muted-foreground">{children}</blockquote>
  ),
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noreferrer" className="break-words underline underline-offset-2">
      {children}
    </a>
  ),
  table: ({ children }) => (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-meta">{children}</table>
    </div>
  ),
  th: ({ children }) => <th className="border border-border px-2 py-1 text-left font-medium">{children}</th>,
  td: ({ children }) => <td className="border border-border px-2 py-1 align-top">{children}</td>,
  // A fenced block arrives as <pre><code class="language-x">; CodeBlock draws
  // its own box, so the outer <pre> is dropped.
  pre: ({ children }) => <>{children}</>,
  code: ({ className, children }) => {
    const text = String(children ?? '')
    const fence = /language-([\w-]+)/.exec(className ?? '')
    if (fence || text.includes('\n')) {
      return <CodeBlock code={text.replace(/\n$/, '')} language={fence?.[1]} />
    }
    return <code className="rounded-sm bg-well px-1 font-mono text-meta">{children}</code>
  },
}

/** Agent prose: GitHub-flavoured markdown with highlighted code. Raw HTML in
 *  the text is never rendered (react-markdown's default, and no rehype-raw). */
export function Markdown({ text }: { text: string }) {
  return (
    <div className="min-w-0 space-y-2 break-words text-body">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  )
}
