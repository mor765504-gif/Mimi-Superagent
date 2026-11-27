/**
 * Filtering, fuzzy text matching, and ordering of one validated index's plugins.
 * Adapted from @deepseek-ai/dsh-plugin-market (packages/boot/plugin-market/src/search.ts)
 * at commit 4b399c39a6d1479cd84ca591b4d7c88e24d38a96 (MIT License).
 *
 * Uses a zero-dependency in-memory BM25 + prefix + bounded Levenshtein search index
 * preserving exact MiniSearch parameters (fields, boosts, prefix, 0.2/max-2 fuzzy, AND combination).
 */

const CJK = String.raw`[[\p{scx=Han}\p{scx=Hira}\p{scx=Kana}\p{scx=Hang}]&&[\p{L}\p{M}\p{N}]]`
const RUN = new RegExp(String.raw`${CJK}+|[[\p{L}\p{M}\p{N}]--${CJK}]+`, 'gv')
const CJK_START = new RegExp(String.raw`^${CJK}`, 'v')

export function searchTerms(text) {
  return [...text.normalize('NFKC').matchAll(RUN)].flatMap(([run]) => {
    if (!CJK_START.test(run)) return [run]
    const chars = Array.from(run)
    return [...chars.slice(1).map((char, position) => `${chars[position]}${char}`), chars.at(-1)]
  })
}

function variants(text) {
  if (text === undefined) return []
  return typeof text === 'string' ? [text] : Object.values(text)
}

const FIELDS = Object.freeze(['name', 'title', 'keywords', 'description', 'author', 'taxonomy'])
const FIELD_BOOSTS = Object.freeze({
  name: 3,
  title: 3,
  keywords: 2,
  description: 1,
  author: 1,
  taxonomy: 1,
})

function boundedLevenshtein(a, b, maxDistance) {
  if (a === b) return 0
  const m = a.length
  const n = b.length
  if (Math.abs(m - n) > maxDistance) return maxDistance + 1
  let prev = new Array(n + 1)
  let curr = new Array(n + 1)
  for (let j = 0; j <= n; j += 1) prev[j] = j
  for (let i = 1; i <= m; i += 1) {
    curr[0] = i
    let rowMin = curr[0]
    const ca = a.charCodeAt(i - 1)
    for (let j = 1; j <= n; j += 1) {
      const cost = ca === b.charCodeAt(j - 1) ? 0 : 1
      const val = Math.min(
        prev[j] + 1,
        curr[j - 1] + 1,
        prev[j - 1] + cost,
      )
      curr[j] = val
      if (val < rowMin) rowMin = val
    }
    if (rowMin > maxDistance) return maxDistance + 1
    const tmp = prev
    prev = curr
    curr = tmp
  }
  return prev[n]
}

class ZeroDepSearchEngine {
  constructor(docs) {
    this.docCount = docs.length
    this.termPostings = new Map()
    this.fieldLengths = new Map()
    this.avgFieldLength = {}

    const totalLengths = Object.fromEntries(FIELDS.map(f => [f, 0]))
    for (const doc of docs) {
      const lengths = {}
      for (const field of FIELDS) {
        const tokens = searchTerms(doc[field] ?? '').map(t => t.toLowerCase())
        lengths[field] = tokens.length
        totalLengths[field] += tokens.length
        for (const token of tokens) {
          let byDoc = this.termPostings.get(token)
          if (byDoc === undefined) {
            byDoc = new Map()
            this.termPostings.set(token, byDoc)
          }
          let fieldCounts = byDoc.get(doc.id)
          if (fieldCounts === undefined) {
            fieldCounts = {}
            byDoc.set(doc.id, fieldCounts)
          }
          fieldCounts[field] = (fieldCounts[field] ?? 0) + 1
        }
      }
      this.fieldLengths.set(doc.id, lengths)
    }
    for (const field of FIELDS) {
      this.avgFieldLength[field] = this.docCount > 0 ? Math.max(1, totalLengths[field] / this.docCount) : 1
    }
    this.vocabulary = [...this.termPostings.keys()]
  }

  search(rawQuery) {
    const qTerms = [...new Set(searchTerms(rawQuery).map(t => t.toLowerCase()))]
    if (qTerms.length === 0 || this.docCount === 0) return []

    const perQueryTermScores = []
    for (const qTerm of qTerms) {
      const maxEdits = qTerm.length >= 4 ? Math.min(2, Math.round(qTerm.length * 0.2)) : 0
      const docScores = new Map()

      for (const indexedTerm of this.vocabulary) {
        let weight = 0
        if (indexedTerm === qTerm) {
          weight = 1.0
        } else if (indexedTerm.startsWith(qTerm)) {
          weight = 0.375
        } else if (maxEdits > 0) {
          const dist = boundedLevenshtein(qTerm, indexedTerm, maxEdits)
          if (dist <= maxEdits) {
            weight = 0.45 / (1 + dist)
          }
        }
        if (weight === 0) continue

        const postings = this.termPostings.get(indexedTerm)
        const df = postings.size
        const idf = Math.log(1 + (this.docCount - df + 0.5) / (df + 0.5))

        for (const [docId, fieldCounts] of postings.entries()) {
          const lengths = this.fieldLengths.get(docId)
          let termDocScore = 0
          for (const field of FIELDS) {
            const tf = fieldCounts[field] ?? 0
            if (tf === 0) continue
            const boost = FIELD_BOOSTS[field]
            const dl = lengths[field] || 1
            const avgdl = this.avgFieldLength[field]
            const k1 = 1.2
            const b = 0.7
            const bm25 = idf * ((tf * (k1 + 1)) / (tf + k1 * (1 - b + b * (dl / avgdl))))
            termDocScore += boost * weight * bm25
          }
          docScores.set(docId, (docScores.get(docId) ?? 0) + termDocScore)
        }
      }

      if (docScores.size === 0) return []
      perQueryTermScores.push(docScores)
    }

    // AND combination across all query terms
    const [first, ...rest] = perQueryTermScores
    const results = []
    for (const [docId, firstScore] of first.entries()) {
      let totalScore = firstScore
      let matchedAll = true
      for (const other of rest) {
        const s = other.get(docId)
        if (s === undefined) {
          matchedAll = false
          break
        }
        totalScore += s
      }
      if (matchedAll) {
        results.push({ id: docId, score: totalScore })
      }
    }
    return results
  }
}

export class MarketSearch {
  constructor(index) {
    this.index = index
    this.engine = undefined
  }

  async select(selection) {
    const plugins = this.index.plugins
    const text = selection.text ?? ''
    const scores = new Map()
    let positions
    if (searchTerms(text).length === 0) {
      positions = plugins.map((_plugin, position) => position)
    } else {
      for (const result of await this.search(text)) scores.set(result.id, result.score)
      positions = [...scores.keys()].sort((a, b) => a - b)
    }
    const labels = selection.labels ?? []
    const matching = positions.filter((position) => {
      const { metadata } = plugins[position]
      return (selection.category === undefined || metadata.category === selection.category)
        && labels.every(label => metadata.labels.includes(label))
    })
    const sort = selection.sort ?? { kind: 'index' }
    return this.order(matching, sort, scores).map(position => plugins[position])
  }

  async search(text) {
    this.engine ??= this.build()
    return (await this.engine).search(text)
  }

  async build() {
    const { categories, labels } = this.index.metadata
    const title = (declarations, id) => variants(declarations[id]?.title)
    const docs = this.index.plugins.map((plugin, id) => {
      const { category, keywords } = plugin.metadata
      const taxonomy = [
        ...(category === undefined ? [] : title(categories, category)),
        ...plugin.metadata.labels.flatMap(label => title(labels, label)),
      ]
      return {
        id,
        name: plugin.name,
        title: variants(plugin.title).join('\n'),
        keywords: keywords.join('\n'),
        description: variants(plugin.description).join('\n'),
        author: plugin.author ?? '',
        taxonomy: taxonomy.join('\n'),
      }
    })
    return new ZeroDepSearchEngine(docs)
  }

  order(positions, sort, scores) {
    switch (sort.kind) {
      case 'index': return positions
      case 'relevance': return positions.sort((a, b) => (scores.get(b) ?? 0) - (scores.get(a) ?? 0) || a - b)
      case 'published':
      case 'key': {
        const value = (position) => {
          const plugin = this.index.plugins[position]
          if (sort.kind === 'published') return Math.max(...plugin.versions.map(version => version.publishTimestamp))
          return Object.hasOwn(plugin.metadata.sortKeys, sort.id) ? plugin.metadata.sortKeys[sort.id] : undefined
        }
        const sign = sort.direction === 'asc' ? 1 : -1
        return positions.map(position => ({ position, value: value(position) })).sort((a, b) => {
          if (a.value === undefined || b.value === undefined) {
            return a.value === b.value ? a.position - b.position : a.value === undefined ? 1 : -1
          }
          return (a.value - b.value) * sign || a.position - b.position
        }).map(item => item.position)
      }
      default:
        throw new Error(`Unsupported sort kind: ${JSON.stringify(sort)}`)
    }
  }
}
