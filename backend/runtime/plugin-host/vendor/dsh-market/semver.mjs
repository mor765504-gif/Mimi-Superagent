/**
 * Minimal zero-dependency SemVer 2.0.0 and npm range evaluator for DSH market & compatibility checks.
 * Implements the exact subset of node-semver v7 semantics required by:
 * - @deepseek-ai/dsh-plugin-market-index (validRange, rcompare)
 * - @deepseek-ai/dsh-app-boot/plugin-compatibility (valid, satisfies with includePrerelease)
 * - @deepseek-ai/dsh-plugin-market (valid, prerelease, gt)
 */

const MAX_LENGTH = 256
const MAX_RANGE_LENGTH = 2048
const MAX_SAFE_INTEGER = Number.MAX_SAFE_INTEGER

const NUMERIC_RE = /^(?:0|[1-9]\d*)$/
const FULL_SEMVER_RE = /^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$/
const XRANGE_PART = '(0|[1-9]\\d*|x|X|\\*)'
const PRERELEASE_PART = '((?:0|[1-9]\\d*|\\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\\.(?:0|[1-9]\\d*|\\d*[a-zA-Z-][0-9a-zA-Z-]*))*)'
const BUILD_PART = '([0-9a-zA-Z-]+(?:\\.[0-9a-zA-Z-]+)*)'

const HYPHEN_TOKEN = `v?${XRANGE_PART}(?:\\.${XRANGE_PART}(?:\\.${XRANGE_PART}(?:-${PRERELEASE_PART})?(?:\\+${BUILD_PART})?)?)?`
const HYPHEN_RE = new RegExp(`^(?:(.*?)\\s+)?(${HYPHEN_TOKEN})\\s+-\\s+(${HYPHEN_TOKEN})(?:\\s+(.*))?$`)
const PLAIN_XRANGE_RE = new RegExp(`^v?${XRANGE_PART}(?:\\.${XRANGE_PART}(?:\\.${XRANGE_PART}(?:-${PRERELEASE_PART})?(?:\\+${BUILD_PART})?)?)?$`)
const COMPARATOR_TOKEN_RE = new RegExp(`^(\\^|~|>=|<=|>|<|=)?v?${XRANGE_PART}(?:\\.${XRANGE_PART}(?:\\.${XRANGE_PART}(?:-${PRERELEASE_PART})?(?:\\+${BUILD_PART})?)?)?$`)

function isWildcard(part) {
  return part === undefined || part === '' || part === 'x' || part === 'X' || part === '*'
}

function parseIntStrict(raw) {
  if (!NUMERIC_RE.test(raw)) return null
  const num = Number(raw)
  return Number.isSafeInteger(num) && num >= 0 && num <= MAX_SAFE_INTEGER ? num : null
}

export function parse(version) {
  if (typeof version !== 'string') return null
  const trimmed = version.trim()
  if (trimmed.length === 0 || trimmed.length > MAX_LENGTH) return null
  const match = FULL_SEMVER_RE.exec(trimmed)
  if (match === null) return null
  const major = parseIntStrict(match[1])
  const minor = parseIntStrict(match[2])
  const patch = parseIntStrict(match[3])
  if (major === null || minor === null || patch === null) return null

  const prerelease = []
  if (match[4] !== undefined) {
    for (const part of match[4].split('.')) {
      if (NUMERIC_RE.test(part)) {
        const num = parseIntStrict(part)
        if (num === null) return null
        prerelease.push(num)
      } else {
        prerelease.push(part)
      }
    }
  }
  const build = match[5] !== undefined ? match[5].split('.') : []
  const formatted = `${major}.${minor}.${patch}${prerelease.length > 0 ? `-${prerelease.join('.')}` : ''}`
  return { major, minor, patch, prerelease, build, version: formatted }
}

export function valid(version) {
  const parsed = parse(version)
  return parsed === null ? null : parsed.version
}

export function prerelease(version) {
  const parsed = parse(version)
  if (parsed === null || parsed.prerelease.length === 0) return null
  return [...parsed.prerelease]
}

function compareIdentifiers(a, b) {
  const aNum = typeof a === 'number'
  const bNum = typeof b === 'number'
  if (aNum && bNum) return a === b ? 0 : (a < b ? -1 : 1)
  if (aNum && !bNum) return -1
  if (!aNum && bNum) return 1
  return a === b ? 0 : (a < b ? -1 : 1)
}

function compareParsed(a, b) {
  if (a.major !== b.major) return a.major < b.major ? -1 : 1
  if (a.minor !== b.minor) return a.minor < b.minor ? -1 : 1
  if (a.patch !== b.patch) return a.patch < b.patch ? -1 : 1
  const aPre = a.prerelease
  const bPre = b.prerelease
  if (aPre.length === 0 && bPre.length === 0) return 0
  if (aPre.length === 0) return 1
  if (bPre.length === 0) return -1
  const len = Math.min(aPre.length, bPre.length)
  for (let i = 0; i < len; i += 1) {
    const cmp = compareIdentifiers(aPre[i], bPre[i])
    if (cmp !== 0) return cmp
  }
  return aPre.length === bPre.length ? 0 : (aPre.length < bPre.length ? -1 : 1)
}

export function compare(a, b) {
  const pa = typeof a === 'object' && a !== null ? a : parse(a)
  const pb = typeof b === 'object' && b !== null ? b : parse(b)
  if (pa === null || pb === null) throw new TypeError(`Invalid SemVer comparison: ${String(a)} vs ${String(b)}`)
  return compareParsed(pa, pb)
}

export function rcompare(a, b) {
  return compare(b, a)
}

export function gt(a, b) {
  return compare(a, b) > 0
}

export function lt(a, b) {
  return compare(a, b) < 0
}

export function gte(a, b) {
  return compare(a, b) >= 0
}

export function lte(a, b) {
  return compare(a, b) <= 0
}

export function eq(a, b) {
  return compare(a, b) === 0
}

function makeComparator(op, verStr, syntheticZero = false) {
  const sv = parse(verStr)
  if (sv === null) return null
  return { op, semver: sv, syntheticZero }
}

function expandHyphen(leftRaw, rightRaw, includePrerelease) {
  const lm = PLAIN_XRANGE_RE.exec(leftRaw)
  const rm = PLAIN_XRANGE_RE.exec(rightRaw)
  if (lm === null || rm === null) return null

  const [, lM, lmPart, lpPart, lPre] = lm
  const [, rM, rmPart, rpPart, rPre] = rm
  if ((isWildcard(lM) && (!isWildcard(lmPart) || !isWildcard(lpPart) || lPre !== undefined))
    || (isWildcard(lmPart) && (!isWildcard(lpPart) || lPre !== undefined))
    || (isWildcard(lpPart) && lPre !== undefined)) {
    return null
  }
  if ((isWildcard(rM) && (!isWildcard(rmPart) || !isWildcard(rpPart) || rPre !== undefined))
    || (isWildcard(rmPart) && (!isWildcard(rpPart) || rPre !== undefined))
    || (isWildcard(rpPart) && rPre !== undefined)) {
    return null
  }

  const z = includePrerelease ? '-0' : ''
  const out = []
  if (!isWildcard(lM)) {
    if (isWildcard(lmPart)) {
      out.push(`>=${lM}.0.0${z}`)
    } else if (isWildcard(lpPart)) {
      out.push(`>=${lM}.${lmPart}.0${z}`)
    } else {
      out.push(`>=${lM}.${lmPart}.${lpPart}${lPre !== undefined ? `-${lPre}` : ''}`)
    }
  }
  if (!isWildcard(rM)) {
    if (isWildcard(rmPart)) {
      const nextM = parseIntStrict(rM)
      if (nextM === null) return null
      out.push(`<${nextM + 1}.0.0-0`)
    } else if (isWildcard(rpPart)) {
      const nextm = parseIntStrict(rmPart)
      if (nextm === null) return null
      out.push(`<${rM}.${nextm + 1}.0-0`)
    } else if (rPre !== undefined) {
      out.push(`<=${rM}.${rmPart}.${rpPart}-${rPre}`)
    } else {
      out.push(`<=${rM}.${rmPart}.${rpPart}`)
    }
  }
  return out.length === 0 ? '*' : out.join(' ')
}

function expandToken(token, includePrerelease) {
  const match = COMPARATOR_TOKEN_RE.exec(token)
  if (match === null) return null
  const [, rawOp, M, m, p, pre] = match
  const op = rawOp ?? ''

  const wildM = isWildcard(M)
  const wildm = isWildcard(m)
  const wildp = isWildcard(p)

  if ((wildM && (!wildm || !wildp || pre !== undefined))
    || (wildm && (!wildp || pre !== undefined))
    || (wildp && pre !== undefined)) {
    return null
  }

  const z = includePrerelease
  if (wildM) {
    if (op === '<' || op === '>') {
      const c = makeComparator('<', '0.0.0-0', true)
      return c === null ? null : [c]
    }
    return [{ op: 'any' }]
  }

  const MNum = parseIntStrict(M)
  if (MNum === null) return null

  if (wildm) {
    switch (op) {
      case '':
      case '=':
      case '~':
      case '^': {
        const lower = makeComparator('>=', `${MNum}.0.0${z ? '-0' : ''}`, z)
        const upper = makeComparator('<', `${MNum + 1}.0.0-0`, true)
        return lower && upper ? [lower, upper] : null
      }
      case '>=': {
        const lower = makeComparator('>=', `${MNum}.0.0${z ? '-0' : ''}`, z)
        return lower ? [lower] : null
      }
      case '>': {
        const lower = makeComparator('>=', `${MNum + 1}.0.0${z ? '-0' : ''}`, z)
        return lower ? [lower] : null
      }
      case '<': {
        const upper = makeComparator('<', `${MNum}.0.0-0`, true)
        return upper ? [upper] : null
      }
      case '<=': {
        const upper = makeComparator('<', `${MNum + 1}.0.0-0`, true)
        return upper ? [upper] : null
      }
      default:
        return null
    }
  }

  const mNum = parseIntStrict(m)
  if (mNum === null) return null

  if (wildp) {
    switch (op) {
      case '':
      case '=':
      case '~': {
        const lower = makeComparator('>=', `${MNum}.${mNum}.0${z ? '-0' : ''}`, z)
        const upper = makeComparator('<', `${MNum}.${mNum + 1}.0-0`, true)
        return lower && upper ? [lower, upper] : null
      }
      case '^': {
        const lower = makeComparator('>=', `${MNum}.${mNum}.0${z ? '-0' : ''}`, z)
        const upper = MNum === 0
          ? makeComparator('<', `0.${mNum + 1}.0-0`, true)
          : makeComparator('<', `${MNum + 1}.0.0-0`, true)
        return lower && upper ? [lower, upper] : null
      }
      case '>=': {
        const lower = makeComparator('>=', `${MNum}.${mNum}.0${z ? '-0' : ''}`, z)
        return lower ? [lower] : null
      }
      case '>': {
        const lower = makeComparator('>=', `${MNum}.${mNum + 1}.0${z ? '-0' : ''}`, z)
        return lower ? [lower] : null
      }
      case '<': {
        const upper = makeComparator('<', `${MNum}.${mNum}.0-0`, true)
        return upper ? [upper] : null
      }
      case '<=': {
        const upper = makeComparator('<', `${MNum}.${mNum + 1}.0-0`, true)
        return upper ? [upper] : null
      }
      default:
        return null
    }
  }

  const pNum = parseIntStrict(p)
  if (pNum === null) return null
  const fullVer = `${MNum}.${mNum}.${pNum}${pre !== undefined ? `-${pre}` : ''}`

  switch (op) {
    case '':
    case '=': {
      const exact = makeComparator('=', fullVer, false)
      return exact ? [exact] : null
    }
    case '>':
    case '>=':
    case '<':
    case '<=': {
      const isSynthZero = fullVer.endsWith('-0') && pre === '0'
      const comp = makeComparator(op, fullVer, isSynthZero)
      return comp ? [comp] : null
    }
    case '~': {
      const lower = makeComparator('>=', fullVer, false)
      const upper = makeComparator('<', `${MNum}.${mNum + 1}.0-0`, true)
      return lower && upper ? [lower, upper] : null
    }
    case '^': {
      const lower = makeComparator('>=', fullVer, false)
      let upperVer
      if (MNum > 0) upperVer = `${MNum + 1}.0.0-0`
      else if (mNum > 0) upperVer = `0.${mNum + 1}.0-0`
      else upperVer = `0.0.${pNum + 1}-0`
      const upper = makeComparator('<', upperVer, true)
      return lower && upper ? [lower, upper] : null
    }
    default:
      return null
  }
}

function parseComparatorSet(rawPart, includePrerelease) {
  let part = rawPart.trim()
  if (part === '') return [{ op: 'any' }]

  // Join operators separated from their version operand by spaces (e.g., ">= 1.2.0").
  part = part.replace(/(>=|<=|>|<|=|~|\^)\s+/g, '$1')

  // Expand hyphen ranges ("1.2.3 - 2.3.4").
  let safety = 0
  while (/\s+-\s+/.test(part)) {
    safety += 1
    if (safety > 32) return null
    const hm = HYPHEN_RE.exec(part)
    if (hm === null) return null
    const expanded = expandHyphen(hm[2], hm[8], includePrerelease)
    if (expanded === null) return null
    part = [hm[1], expanded, hm[14]].filter(Boolean).join(' ').trim()
  }

  if (part === '') return [{ op: 'any' }]

  const comparators = []
  for (const token of part.split(/\s+/)) {
    if (token === '') continue
    const expanded = expandToken(token, includePrerelease)
    if (expanded === null) return null
    comparators.push(...expanded)
  }
  return comparators.length > 0 ? comparators : null
}

function parseRange(range, includePrerelease = false) {
  if (typeof range !== 'string' || range.length > MAX_RANGE_LENGTH) return null
  const branches = range.split(/\s*\|\|\s*/)
  const sets = []
  for (const branch of branches) {
    const parsedSet = parseComparatorSet(branch, includePrerelease)
    if (parsedSet === null) return null
    sets.push(parsedSet)
  }
  return sets.length > 0 ? sets : null
}

function formatComparatorSet(set) {
  const parts = set
    .filter(c => c.op !== 'any')
    .map(c => `${c.op === '=' ? '' : c.op}${c.semver.version}${c.syntheticZero && !c.semver.version.endsWith('-0') ? '-0' : ''}`)
  return parts.length === 0 ? '*' : parts.join(' ')
}

export function validRange(range, options = {}) {
  const includePrerelease = Boolean(options && options.includePrerelease)
  const sets = parseRange(range, includePrerelease)
  if (sets === null) return null
  return sets.map(formatComparatorSet).join('||')
}

function testComparator(ver, comp) {
  if (comp.op === 'any') return true
  const cmp = compareParsed(ver, comp.semver)
  switch (comp.op) {
    case '=': return cmp === 0
    case '>': return cmp > 0
    case '>=': return cmp >= 0
    case '<': return cmp < 0
    case '<=': return cmp <= 0
    default: return false
  }
}

function testSet(ver, set, includePrerelease) {
  for (const comp of set) {
    if (!testComparator(ver, comp)) return false
  }
  if (ver.prerelease.length > 0 && !includePrerelease) {
    for (const comp of set) {
      if (comp.op === 'any' || comp.syntheticZero) continue
      if (comp.semver.prerelease.length > 0
        && comp.semver.major === ver.major
        && comp.semver.minor === ver.minor
        && comp.semver.patch === ver.patch) {
        return true
      }
    }
    return false
  }
  return true
}

export function satisfies(version, range, options = {}) {
  const ver = parse(version)
  if (ver === null) return false
  const includePrerelease = Boolean(options && options.includePrerelease)
  const sets = parseRange(range, includePrerelease)
  if (sets === null) return false
  return sets.some(set => testSet(ver, set, includePrerelease))
}

const semver = Object.freeze({
  parse,
  valid,
  prerelease,
  compare,
  rcompare,
  gt,
  lt,
  gte,
  lte,
  eq,
  validRange,
  satisfies,
})

export default semver
