// Content checks for a pattern page. One implementation, used in two places:
//   - the browser, on /contribute, so a contributor sees every problem before opening a PR
//   - CI, from scripts/validate-schema.js, so the same rules hold for every page in the repo
// Plain ESM JavaScript (no TypeScript, no Node APIs) so both Node and Next can import it.

import { parse as parseYaml } from 'yaml'

// The single list of pillars and statuses: web/velite.config.ts imports these too.
export const PILLARS = /** @type {const} */ ([
  'inference-and-serving',
  'data-patterns',
  'reliability',
  'retrieval-and-memory',
  'observability-and-evaluation',
  'security-and-trust',
  'cost-and-efficiency',
  'governance',
  'graph-patterns',
  'loop-engineering',
])

export const STATUSES = /** @type {const} */ (['proposed', 'emerging', 'validated-in-production'])

// CONTRIBUTING.md, "Required Sections (in order)".
// First line of every Example Scenario, so readers know the story is made up.
export const SCENARIO_LABEL = '*Illustrative scenario: the team, product and details are made up.*'

export const REQUIRED_SECTIONS = [
  'What It Is',
  'The Problem It Solves',
  'Example Scenario',
  'How It Works',
  'When to Use It',
  'When NOT to Use It',
  'Trade-offs',
  'Failure Modes',
  'Implementation Example',
  'Tool Landscape',
  'Related Patterns',
  'Further Reading',
]

const MAX_BYTES = 100_000
const EXAMPLE_PATH = /^examples\/[a-z_]+\/[a-z_]+\.py$/
const GITHUB_HANDLE = /^@[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$/
const TAG = /^[a-z0-9-]+$/
const UNSAFE_HTML = [
  [/<script\b/i, '<script>'],
  [/<iframe\b/i, '<iframe>'],
  [/<object\b/i, '<object>'],
  [/<embed\b/i, '<embed>'],
  [/<style\b/i, '<style>'],
  [/<form\b/i, '<form>'],
  [/<[a-z][^>]*\son[a-z]+\s*=/i, 'an inline event handler (on…=)'],
  [/\]\(\s*javascript:|(?:href|src)\s*=\s*["']?\s*javascript:/i, 'a javascript: URL'],
]

// The one title normaliser: web/lib/patterns.ts and scripts/validate-schema.js import it.
export function normalizeTitle(s) {
  return String(s)
    .toLowerCase()
    .replace(/[–—]/g, '-')
    .replace(/[^a-z0-9\s-]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

export function slugify(title) {
  return normalizeTitle(title).replace(/\s+/g, '-').replace(/-+/g, '-').replace(/^-|-$/g, '')
}

/** Split "---\nyaml\n---\nbody". Returns null when there is no frontmatter block. */
export function splitFrontmatter(source) {
  const m = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/.exec(source.replace(/^﻿/, ''))
  return m ? { yaml: m[1], body: m[2] } : null
}

/** H2 sections of a markdown body, ignoring anything inside fenced code blocks. */
export function sections(body) {
  const out = []
  let fence = null
  let current = null
  for (const line of body.split(/\r?\n/)) {
    const f = /^\s*(```+|~~~+)/.exec(line)
    if (f) {
      if (!fence) fence = f[1][0]
      else if (f[1][0] === fence) fence = null
    }
    const h = !fence && !f ? /^##\s+(.+?)\s*#*\s*$/.exec(line) : null
    if (h) {
      current = { heading: h[1].trim(), lines: [] }
      out.push(current)
    } else if (current) {
      current.lines.push(line)
    }
  }
  return out.map((s) => ({ heading: s.heading, text: s.lines.join('\n').trim() }))
}

/** Markdown with fenced code blocks and inline code removed, for checks that should ignore code. */
function withoutCode(body) {
  return body.replace(/^(\s*)(```+|~~~+)[\s\S]*?^\1\2\s*$/gm, '').replace(/`[^`\n]*`/g, '')
}

/**
 * Run every check on one pattern file.
 *
 * @param {string} source  The whole .md file.
 * @param {object} ctx
 * @param {string[]} ctx.existingTitles  Titles of patterns already in the repo.
 * @param {string} [ctx.selfTitle]       In CI, this page's own title (excluded from the duplicate check).
 * @param {string} [ctx.author]          On /contribute, the submitter's GitHub handle (with or without @).
 * @returns {{ checks: {id: string, label: string, ok: boolean, level: 'error'|'warning', detail?: string}[],
 *             frontmatter: Record<string, any> | null, errors: number, warnings: number, path: string | null }}
 */
export function checkPattern(source, ctx = { existingTitles: [] }) {
  const checks = []
  const add = (id, label, ok, detail, level = 'error') => checks.push({ id, label, ok: !!ok, level, detail: ok ? undefined : detail })
  const done = (fm, path) => {
    const failed = checks.filter((c) => !c.ok)
    return {
      checks,
      frontmatter: fm,
      errors: failed.filter((c) => c.level === 'error').length,
      warnings: failed.filter((c) => c.level === 'warning').length,
      path,
    }
  }

  add('size', 'File is under 100 KB', new TextEncoder().encode(source).length <= MAX_BYTES, 'Pattern pages should be well under 100 KB.')

  const parts = splitFrontmatter(source)
  if (!parts) {
    add('frontmatter', 'Starts with a YAML frontmatter block (--- … ---)', false, 'The file must begin with "---", the frontmatter fields, then "---".')
    return done(null, null)
  }
  let fm = null
  try {
    fm = parseYaml(parts.yaml)
  } catch (e) {
    add('frontmatter', 'Frontmatter is valid YAML', false, String(e?.message ?? e).split('\n')[0])
    return done(null, null)
  }
  if (!fm || typeof fm !== 'object' || Array.isArray(fm)) {
    add('frontmatter', 'Frontmatter is a set of key: value fields', false, 'Expected fields such as title:, pillar:, status:.')
    return done(null, null)
  }
  add('frontmatter', 'Frontmatter is valid YAML', true)

  // --- frontmatter fields -------------------------------------------------
  const title = typeof fm.title === 'string' ? fm.title.trim() : ''
  add('title', 'title is 3–100 characters', title.length >= 3 && title.length <= 100, 'Add a title: field, 3 to 100 characters.')

  if (title) {
    const own = ctx.selfTitle ? normalizeTitle(ctx.selfTitle) : null
    const taken = ctx.existingTitles.map(normalizeTitle).filter((t) => t !== own)
    add('title-unique', 'title is not already a pattern', !taken.includes(normalizeTitle(title)), `"${title}" already exists. Improve that page instead, or pick a distinct name.`)
  }

  add('pillar', 'pillar is a valid pillar', PILLARS.includes(fm.pillar), `pillar must be one of: ${PILLARS.join(', ')}.`)
  add('status', 'status is a valid status', STATUSES.includes(fm.status), `status must be one of: ${STATUSES.join(', ')}.`)

  const tags = fm.tags
  add(
    'tags',
    'tags: 1–10 lowercase-hyphenated tags',
    Array.isArray(tags) && tags.length >= 1 && tags.length <= 10 && tags.every((t) => typeof t === 'string' && TAG.test(t)),
    'tags must be a list of 1 to 10 tags like [caching, cost-control].',
  )

  const desc = typeof fm.description === 'string' ? fm.description.trim() : ''
  add('description', 'description is one line, 20–300 characters', desc.length >= 20 && desc.length <= 300 && !desc.includes('\n'), 'Add a one-line description: (20 to 300 characters) for pattern cards and search.')

  const contributors = fm.contributors
  const contributorsOk = Array.isArray(contributors) && contributors.length > 0 && contributors.every((c) => typeof c === 'string' && GITHUB_HANDLE.test(c))
  add('contributors', 'contributors lists GitHub handles like "@name"', contributorsOk, 'contributors must be a list of GitHub usernames, each starting with @, e.g. ["@octocat"].')

  if (ctx.author !== undefined) {
    const handle = ctx.author.trim().replace(/^@?/, '@')
    const ok = handle.length > 1 && GITHUB_HANDLE.test(handle) && Array.isArray(contributors) && contributors.some((c) => String(c).toLowerCase() === handle.toLowerCase())
    add('author', 'Your GitHub username is in contributors (that is how you are credited)', ok, handle.length > 1 ? `Add "${handle}" to contributors.` : 'Enter your GitHub username above.')
  }

  add('last-updated', 'last_updated is YYYY-MM', typeof fm.last_updated === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(fm.last_updated), 'Set last_updated: "YYYY-MM" (quoted), e.g. "2026-12".')

  const example = fm.example
  if (example === undefined || example === null || example === '') {
    add(
      'example',
      'Has a tested example, or is status: proposed',
      fm.status === 'proposed',
      'Only proposed patterns may skip the example. Set status: proposed, or add example: examples/<pillar>/<name>.py with its test.',
    )
  } else {
    add('example', 'example path looks like examples/<pillar>/<name>.py', typeof example === 'string' && EXAMPLE_PATH.test(example), 'example must look like examples/reliability/circuit_breaker.py.')
  }

  const related = fm.related
  if (related !== undefined && related !== null) {
    const known = new Set(ctx.existingTitles.map(normalizeTitle))
    const list = Array.isArray(related) ? related : [related]
    const missing = list.filter((r) => !known.has(normalizeTitle(r)))
    add('related', 'Every related entry matches an existing pattern title', Array.isArray(related) && missing.length === 0, missing.length ? `No pattern is titled: ${missing.map((m) => `"${m}"`).join(', ')}.` : 'related must be a list of titles.')
  }

  // --- body ---------------------------------------------------------------
  const body = parts.body
  const found = sections(body)
  const headings = found.map((s) => s.heading)
  const missing = REQUIRED_SECTIONS.filter((h) => !headings.includes(h))
  add('sections-present', 'Has all 12 required sections', missing.length === 0, `Missing: ${missing.map((h) => `"## ${h}"`).join(', ')}.`)

  if (missing.length === 0) {
    const order = REQUIRED_SECTIONS.map((h) => headings.indexOf(h))
    const inOrder = order.every((v, i) => i === 0 || v > order[i - 1])
    add('sections-order', 'Required sections are in the template order', inOrder, `Order must be: ${REQUIRED_SECTIONS.join(' → ')}.`)

    const empty = REQUIRED_SECTIONS.filter((h) => !found.find((s) => s.heading === h)?.text)
    add('sections-filled', 'No required section is empty', empty.length === 0, `Empty: ${empty.join(', ')}.`)

    const scenario = found.find((s) => s.heading === 'Example Scenario')?.text ?? ''
    add('scenario-label', 'Example Scenario starts with the illustrative label', scenario.startsWith(SCENARIO_LABEL), `Start the section with this line:\n${SCENARIO_LABEL}`)
    add(
      'scenario-beats',
      'Example Scenario has "Without the pattern." and "With the pattern." paragraphs',
      /\*\*Without the pattern\.\*\*/.test(scenario) && /\*\*With the pattern\.\*\*/.test(scenario),
      'Add a paragraph starting **Without the pattern.** and one starting **With the pattern.**',
      'warning',
    )

    const reading = found.find((s) => s.heading === 'Further Reading')?.text ?? ''
    const links = (reading.match(/\]\((https?:\/\/[^)\s]+)\)|<https?:\/\/[^>]+>/g) ?? []).length
    add('further-reading', 'Further Reading has at least 2 links', links >= 2, `Found ${links}. Add 2 to 4 primary references you have read.`, links >= 1 ? 'warning' : 'error')

    const tradeoffs = found.find((s) => s.heading === 'Trade-offs')?.text ?? ''
    const items = (tradeoffs.match(/^\s*(?:[-*+]|\d+\.|\|)/gm) ?? []).length
    add('trade-offs', 'Trade-offs lists at least 2 items', items >= 2, 'List 2 to 4 honest trade-offs as bullets or a table.', 'warning')
  }

  const marker = /<!-- example: (\S+) -->[\s\S]*?<!-- \/example -->/.exec(body)
  if (example) {
    add('example-marker', 'Implementation Example has the synced example block', marker && marker[1] === example, `Add an empty block that CI fills from the example:\n<!-- example: ${example} -->\n<!-- /example -->`)
  } else {
    add('example-marker', 'No example block without an example: field', !marker, 'Remove the <!-- example: … --> block, or set example: in the frontmatter.')
  }

  const placeholders = [
    /\bTODO\b/.test(withoutCode(body)) && 'TODO',
    /https?:\/\/(www\.)?example\.com/.test(body) && 'example.com links',
    /^your pattern name$/i.test(title) && 'the template title',
    Array.isArray(contributors) && contributors.includes('@your-github-username') && '@your-github-username',
  ].filter(Boolean)
  add('placeholders', 'No template placeholders left', placeholders.length === 0, `Replace ${placeholders.join(', ')}.`)

  const prose = withoutCode(body)
  const unsafe = UNSAFE_HTML.filter(([re]) => re.test(prose)).map(([, name]) => name)
  add('safe-html', 'No scripts, iframes or other active HTML', unsafe.length === 0, `Remove ${unsafe.join(', ')}.`)

  const path = PILLARS.includes(fm.pillar) && title ? `content/patterns/${fm.pillar}/${slugify(title)}.md` : null
  return done(fm, path)
}
