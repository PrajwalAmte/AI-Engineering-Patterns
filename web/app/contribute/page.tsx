import type { Metadata } from 'next'
import { patterns } from '@/.velite'
import { SubmitPattern } from '@/components/contribute/SubmitPattern'
import { OG_IMAGE, REPO_URL, SITE_NAME, SITE_URL } from '@/lib/site'

export const metadata: Metadata = {
  title: 'Contribute a pattern',
  description: 'Write a pattern as one Markdown file, check it in your browser against every requirement, and send it as a pull request credited to you.',
  alternates: { canonical: `${SITE_URL}/contribute/` },
  openGraph: { title: `Contribute a pattern · ${SITE_NAME}`, url: `${SITE_URL}/contribute/`, images: [OG_IMAGE] },
}

export default function ContributePage() {
  const titles = patterns.map((p) => p.title).sort((a, b) => a.localeCompare(b))

  return (
    <main className="max-w-5xl mx-auto px-6 py-12">
      <div className="mb-8">
        <h1 className="text-3xl font-bold tracking-tight text-gray-900 dark:text-gray-50 mb-3">Contribute a pattern</h1>
        <p className="text-gray-600 dark:text-gray-300 leading-relaxed max-w-3xl">
          Write your pattern as one Markdown file. This page checks it against every requirement in your browser, then
          sends it to GitHub as a pull request from your account. When a maintainer merges it, the pattern goes live with
          your name on it.
        </p>
      </div>

      <ol className="grid sm:grid-cols-4 gap-3 mb-10 text-sm">
        {[
          ['Write', 'Start from the template, or drop in your own .md file.'],
          ['Check', 'Every requirement is checked as you type. Fix anything red.'],
          ['Send', 'Opens GitHub with your file ready. Choose "Propose changes" to open a pull request.'],
          ['Review', 'CI runs the same checks again. A maintainer reviews and merges.'],
        ].map(([title, text], i) => (
          <li key={title} className="rounded-lg border border-gray-200 dark:border-gray-800 p-4">
            <span className="block text-xs font-semibold text-[var(--accent)] mb-1">Step {i + 1}</span>
            <span className="block font-semibold text-gray-900 dark:text-gray-50 mb-1">{title}</span>
            <span className="text-gray-500 dark:text-gray-400">{text}</span>
          </li>
        ))}
      </ol>

      <SubmitPattern existingTitles={titles} repoUrl={REPO_URL} />

      <p className="mt-10 text-sm text-gray-500 dark:text-gray-400">
        Pages sent from here can be status <code>proposed</code> with no code. To go further, add a runnable, tested
        example as described in{' '}
        <a href={`${REPO_URL}/blob/main/CONTRIBUTING.md`} target="_blank" rel="noopener noreferrer" className="text-[var(--accent)] hover:underline">
          CONTRIBUTING.md
        </a>
        .
      </p>
    </main>
  )
}
