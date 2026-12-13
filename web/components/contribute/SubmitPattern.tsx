'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import { parseDocument } from 'yaml'
import { checkPattern, PILLARS, REQUIRED_SECTIONS, SCENARIO_LABEL, splitFrontmatter } from '@/lib/pattern-checks.mjs'

interface Props {
  existingTitles: string[]
  repoUrl: string
}

type Check = ReturnType<typeof checkPattern>['checks'][number]

const DRAFT_KEY = 'aiep-contribute-draft'
// GitHub's "new file" page reads the content from the URL. Long URLs get rejected,
// so past this length we open the page with the path only and the user pastes.
const MAX_PREFILL_URL = 7000

function template(handle: string) {
  const month = new Date().toISOString().slice(0, 7)
  const sections = REQUIRED_SECTIONS.map((h) => {
    if (h === 'Example Scenario')
      return `## ${h}\n\n${SCENARIO_LABEL}\n\nTODO: the setting, one team and product.\n\n**Without the pattern.** TODO: what goes wrong.\n\n**With the pattern.** TODO: the same moment, handled.`
    if (h === 'Implementation Example')
      return `## ${h}\n\nNo tested example yet. Describe in a few lines how you would implement it.`
    if (h === 'Trade-offs') return `## ${h}\n\n- **First trade-off.** What you give up.\n- **Second trade-off.** What you give up.`
    if (h === 'Further Reading')
      return `## ${h}\n\n- [Primary reference one](https://example.com)\n- [Primary reference two](https://example.com)`
    return `## ${h}\n\nTODO`
  }).join('\n\n')

  return `---
title: "Your Pattern Name"
pillar: reliability
status: proposed
tags: [tag-one, tag-two]
related: []
contributors: ["${handle ? '@' + handle.replace(/^@/, '') : '@your-github-username'}"]
last_updated: "${month}"
description: "One line: what the pattern does and why it matters."
---

${sections}
`
}

function addContributor(source: string, handle: string) {
  const parts = splitFrontmatter(source)
  if (!parts) return source
  const doc = parseDocument(parts.yaml)
  const at = '@' + handle.trim().replace(/^@/, '')
  const current = doc.toJS()?.contributors
  const list: string[] = Array.isArray(current) ? current.filter((c: unknown) => typeof c === 'string' && c.startsWith('@') && c !== '@your-github-username') : []
  if (!list.some((c) => c.toLowerCase() === at.toLowerCase())) list.push(at)
  doc.set('contributors', doc.createNode(list, { flow: true }))
  return `---\n${doc.toString({ lineWidth: 0 }).trimEnd()}\n---\n${parts.body.startsWith('\n') ? parts.body : '\n' + parts.body}`
}

function CheckRow({ check }: { check: Check }) {
  const icon = check.ok ? '✓' : check.level === 'error' ? '✕' : '!'
  const color = check.ok
    ? 'text-emerald-600 dark:text-emerald-400'
    : check.level === 'error'
      ? 'text-red-600 dark:text-red-400'
      : 'text-amber-600 dark:text-amber-400'
  return (
    <li className="flex gap-2 py-1.5">
      <span aria-hidden className={`w-4 shrink-0 font-bold ${color}`}>{icon}</span>
      <span className="min-w-0">
        <span className={check.ok ? 'text-gray-600 dark:text-gray-300' : 'text-gray-900 dark:text-gray-50'}>
          <span className="sr-only">{check.ok ? 'Passed: ' : check.level === 'error' ? 'Failed: ' : 'Warning: '}</span>
          {check.label}
        </span>
        {check.detail && <span className="block whitespace-pre-wrap text-xs text-gray-500 dark:text-gray-400 mt-0.5">{check.detail}</span>}
      </span>
    </li>
  )
}

export function SubmitPattern({ existingTitles, repoUrl }: Props) {
  const [source, setSource] = useState('')
  const [author, setAuthor] = useState('')
  const [notice, setNotice] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)

  // Keep the draft in this browser so a reload doesn't lose work.
  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(DRAFT_KEY) ?? 'null')
      if (saved?.source) setSource(saved.source)
      if (saved?.author) setAuthor(saved.author)
    } catch {}
  }, [])
  useEffect(() => {
    try {
      localStorage.setItem(DRAFT_KEY, JSON.stringify({ source, author }))
    } catch {}
  }, [source, author])

  const report = useMemo(
    () => (source.trim() ? checkPattern(source, { existingTitles, author }) : null),
    [source, author, existingTitles],
  )
  const ready = !!report && report.errors === 0 && !!report.path
  const authorCheck = report?.checks.find((c) => c.id === 'author')
  const canFixAuthor = !!report?.frontmatter && authorCheck && !authorCheck.ok && /^@?[A-Za-z0-9][A-Za-z0-9-]{0,38}$/.test(author.trim())

  async function loadFile(file: File) {
    if (!/\.(md|markdown)$/i.test(file.name)) {
      setNotice('Choose a Markdown file (.md).')
      return
    }
    setSource(await file.text())
    setNotice(`Loaded ${file.name}.`)
  }

  function download() {
    if (!report?.path) return
    const url = URL.createObjectURL(new Blob([source], { type: 'text/markdown' }))
    const a = document.createElement('a')
    a.href = url
    a.download = report.path.split('/').pop()!
    a.click()
    URL.revokeObjectURL(url)
  }

  async function sendToGitHub() {
    if (!ready || !report?.path) return
    const dir = report.path.slice(0, report.path.lastIndexOf('/'))
    const name = report.path.slice(report.path.lastIndexOf('/') + 1)
    const base = `${repoUrl}/new/main/${dir}?filename=${encodeURIComponent(name)}`
    const full = `${base}&value=${encodeURIComponent(source)}`
    let copied = false
    try {
      await navigator.clipboard.writeText(source)
      copied = true
    } catch {}
    if (full.length <= MAX_PREFILL_URL) {
      window.open(full, '_blank', 'noopener')
      setNotice('GitHub opened in a new tab with your file filled in. Sign in, then choose "Propose changes" and "Create pull request".')
    } else {
      window.open(base, '_blank', 'noopener')
      setNotice(
        copied
          ? 'Your file is too long to pass in the link, so it has been copied. On GitHub, paste it into the editor (Cmd/Ctrl+V), then choose "Propose changes" and "Create pull request".'
          : 'Your file is too long to pass in the link and could not be copied. Use "Download .md", open the file, copy everything, and paste it into the GitHub editor.',
      )
    }
  }

  const inputClass =
    'w-full rounded-md border border-gray-300 dark:border-gray-700 bg-white dark:bg-gray-900 px-3 py-2 text-sm text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-[var(--accent)]'
  const button =
    'inline-flex items-center h-9 rounded-md px-3 text-sm font-medium border border-gray-300 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-50 disabled:cursor-not-allowed'

  return (
    <div className="grid lg:grid-cols-[minmax(0,1fr)_22rem] gap-6">
      <section aria-label="Your pattern">
        <label htmlFor="gh-user" className="block text-sm font-medium text-gray-700 dark:text-gray-200 mb-1">
          Your GitHub username
        </label>
        <div className="flex gap-2 mb-1">
          <input
            id="gh-user"
            className={inputClass}
            placeholder="octocat"
            autoComplete="username"
            value={author}
            onChange={(e) => setAuthor(e.target.value)}
          />
        </div>
        <p className="text-xs text-gray-500 dark:text-gray-400 mb-5">
          It goes in the page&apos;s <code>contributors</code> list and is shown as the author. Use the account you will
          open the pull request from.
        </p>

        <div className="flex flex-wrap items-center gap-2 mb-2">
          <button
            type="button"
            className={button}
            onClick={() => {
              if (source.trim() && !confirm('Replace what you have written with the template?')) return
              setSource(template(author.trim()))
              setNotice('Template loaded. Replace every TODO.')
            }}
          >
            Start from template
          </button>
          <button type="button" className={button} onClick={() => fileInput.current?.click()}>
            Upload .md file
          </button>
          <input
            ref={fileInput}
            type="file"
            accept=".md,.markdown,text/markdown"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) loadFile(f)
              e.target.value = ''
            }}
          />
          {source && (
            <button
              type="button"
              className={`${button} ml-auto`}
              onClick={() => {
                if (confirm('Clear the editor?')) setSource('')
              }}
            >
              Clear
            </button>
          )}
        </div>

        <label htmlFor="pattern-md" className="sr-only">
          Pattern Markdown
        </label>
        <textarea
          id="pattern-md"
          value={source}
          onChange={(e) => setSource(e.target.value)}
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragging(false)
            const f = e.dataTransfer.files?.[0]
            if (f) loadFile(f)
          }}
          spellCheck={false}
          placeholder="Paste your pattern here, drop a .md file, or start from the template."
          className={`${inputClass} font-mono text-[13px] leading-relaxed h-[36rem] resize-y ${dragging ? 'ring-2 ring-[var(--accent)]' : ''}`}
        />
        <p className="text-xs text-gray-500 dark:text-gray-400 mt-1">Your draft is saved in this browser only.</p>
      </section>

      <aside aria-label="Checks" className="lg:sticky lg:top-20 self-start rounded-lg border border-gray-200 dark:border-gray-800 p-4">
        <h2 className="font-semibold text-gray-900 dark:text-gray-50 mb-1">Requirement checks</h2>
        {!report ? (
          <p className="text-sm text-gray-500 dark:text-gray-400">Checks appear here as you write.</p>
        ) : (
          <>
            <p className="text-sm mb-2" role="status">
              {report.errors === 0 ? (
                <span className="text-emerald-700 dark:text-emerald-400 font-medium">
                  Ready to send{report.warnings ? `, with ${report.warnings} warning${report.warnings > 1 ? 's' : ''}` : ''}.
                </span>
              ) : (
                <span className="text-red-700 dark:text-red-400 font-medium">
                  {report.errors} problem{report.errors > 1 ? 's' : ''} to fix.
                </span>
              )}
            </p>
            {canFixAuthor && (
              <button type="button" className={`${button} mb-2 w-full justify-center`} onClick={() => setSource(addContributor(source, author))}>
                Add @{author.trim().replace(/^@/, '')} to contributors
              </button>
            )}
            <ul className="text-sm divide-y divide-gray-100 dark:divide-gray-800 max-h-[26rem] overflow-y-auto">
              {[...report.checks]
                .sort((a, b) => Number(a.ok) - Number(b.ok) || (a.level === 'error' ? -1 : 1))
                .map((c) => (
                  <CheckRow key={c.id} check={c} />
                ))}
            </ul>
          </>
        )}

        <div className="mt-4 pt-4 border-t border-gray-200 dark:border-gray-800">
          <p className="text-xs text-gray-500 dark:text-gray-400 mb-1">File path in the repo</p>
          <p className="font-mono text-xs break-all text-gray-800 dark:text-gray-200 mb-3">
            {report?.path ?? `content/patterns/<${PILLARS[2]}>/<your-pattern-name>.md`}
          </p>
          <button
            type="button"
            disabled={!ready}
            onClick={sendToGitHub}
            className="w-full inline-flex justify-center items-center h-10 rounded-md bg-[var(--accent)] text-white text-sm font-semibold hover:opacity-90 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            Send to GitHub as a pull request
          </button>
          <button type="button" disabled={!report?.path} onClick={download} className={`${button} w-full justify-center mt-2`}>
            Download .md
          </button>
          {notice && (
            <p className="mt-3 text-xs text-gray-600 dark:text-gray-300" role="status">
              {notice}
            </p>
          )}
          <p className="mt-3 text-xs text-gray-500 dark:text-gray-400">
            You need a free GitHub account. GitHub forks the repo for you and opens the pull request from your account.
          </p>
        </div>
      </aside>
    </div>
  )
}
