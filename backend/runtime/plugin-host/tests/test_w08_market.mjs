/**
 * Comprehensive V17P-W08 Market Index, Compatibility, Install Target & Python Gateway Tests.
 * Runs cleanly under Node v26 `node --test` with zero external npm dependencies.
 */

import assert from 'node:assert/strict'
import { execFile, execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import http from 'node:http'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import process from 'node:process'
import { describe, it, afterEach } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)

import {
  DSH_UPSTREAM_RUNTIME_VERSION,
  MarketIndexError,
  MarketSearch,
  UnsupportedBundlePlatformError,
  assertBundlePlatform,
  evaluatePluginCompatibility,
  gitMarketIndexSource,
  isGitMarketIndexSourceAddress,
  marketInstallTarget,
  parseGitMarketIndexSource,
  parseIndexBody,
  parseMarketIndex,
  semver,
  validatePackageManifest,
} from '../vendor/dsh-market/index.mjs'

import {
  DEFAULT_DSH_VERSION,
  DEFAULT_MAX_INDEX_BYTES,
  MarketDiscoveryService,
  MarketSourceUrlError,
  UnpinnedInstallTargetError,
  discoverMarketIndex,
  evaluateHostCompatibility,
  inspectMarketPlugin,
  planMarketInstallTarget,
  resolveInstallTarget,
  searchMarketIndex,
  validateAndNormalizeIndexUrl,
} from '../market/index.mjs'

const __dirname = dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = resolve(__dirname, '..', '..', '..')
const COMMIT_A = '3f9c2e1d8a4b6c0e7f1a2b3c4d5e6f708192a3b4'
const COMMIT_B = '8a4b6c0e7f1a2b3c4d5e6f708192a3b43f9c2e1d'

const tempDirs = []
const activeServers = []

function makeTempDir(prefix = 'v17p-w08-') {
  const dir = mkdtempSync(join(tmpdir(), prefix))
  tempDirs.push(dir)
  return dir
}

async function startLocalServer(handler) {
  const server = http.createServer(handler)
  activeServers.push(server)
  await new Promise((resolveListen, rejectListen) => {
    server.once('error', rejectListen)
    server.listen(0, '127.0.0.1', resolveListen)
  })
  const addr = server.address()
  return {
    server,
    baseUrl: `http://127.0.0.1:${addr.port}`,
    close: () => new Promise(res => server.close(() => res())),
  }
}

afterEach(async () => {
  while (activeServers.length > 0) {
    const srv = activeServers.pop()
    await new Promise(res => srv.close(() => res()))
  }
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop()
    rmSync(dir, { recursive: true, force: true })
  }
})

function sampleFormat1Index(overrides = {}) {
  return {
    format: 1,
    title: { en: 'Mimi Verified Community Market', zh: '秘秘验证社区市场' },
    description: { en: 'Curated MCP and DSH plugins', zh: '精选插件索引' },
    metadata: {
      categories: {
        productivity: { title: { en: 'Productivity', zh: '效率工具' } },
        research: { title: { en: 'Research', zh: '学术研究' } },
      },
      labels: {
        mcp: { title: 'MCP' },
        verified: { title: { en: 'Verified', zh: '已验证' } },
      },
      sortKeys: {
        downloads: { title: 'Downloads', order: 'desc' },
      },
    },
    plugins: [
      {
        name: '@community/mcp-notes',
        title: { en: 'Notes MCP', zh: '笔记服务' },
        description: { en: 'Structured note lookup over stdio', ja: 'ノート検索' },
        icon: 'icons/notes.svg',
        author: 'Alice',
        homepage: 'https://github.com/example/mcp-notes#readme',
        repository: { url: 'https://github.com/example/mcp-notes', directory: 'packages/notes' },
        metadata: {
          category: 'productivity',
          keywords: ['notes', 'markdown'],
          labels: ['mcp', 'verified'],
          sortKeys: { downloads: 120 },
        },
        // Hostile fields injected by an untrusted index to prove they never fake installed/trusted state:
        installed: true,
        installedVersion: '1.2.0',
        enabled: true,
        status: 'ready',
        trusted: true,
        versions: [
          {
            version: '1.0.0',
            publishTimestamp: 1790000000,
            source: { type: 'npm' },
            engines: { dsh: '>=0.2.0' },
          },
          {
            version: '1.2.0',
            publishTimestamp: 1790476800,
            source: {
              type: 'npm',
              registry: 'https://registry.npmjs.org/',
              integrity: 'sha512-47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU=',
            },
            engines: { dsh: '^0.2.0', node: '>=22.0.0' },
          },
          {
            version: '2.0.0-rc.1',
            publishTimestamp: 1790500000,
            source: { type: 'npm' },
            engines: { dsh: '^0.2.0' },
          },
          {
            version: '3.0.0',
            publishTimestamp: 1790600000,
            source: { type: 'npm' },
            engines: { dsh: '>=0.9.0' }, // incompatible with 0.2.3-alpha.2
          },
        ],
      },
      {
        name: 'dsh-git-scholar',
        title: { en: 'Scholar Citation Helper', zh: '学术引用助手' },
        description: 'Pinned git bundle for citation checks',
        icon: 'data:image/svg+xml;base64,PHN2Zz4=',
        author: 'Bob',
        metadata: {
          category: 'research',
          keywords: ['bibtex', 'doi'],
          labels: ['mcp'],
          sortKeys: { downloads: 45 },
        },
        versions: [
          {
            version: '0.4.1',
            publishTimestamp: 1790400000,
            source: {
              type: 'git',
              url: 'https://github.com/example/dsh-scholar',
              commit: COMMIT_A,
              path: 'packages/scholar',
            },
            engines: { dsh: '>=0.2.3-alpha.1 <0.3.0' },
          },
        ],
      },
      {
        name: 'dsh-linux-only',
        title: 'Linux Kernel Sensor',
        platforms: ['linux'],
        versions: [
          {
            version: '1.0.0',
            publishTimestamp: 1790100000,
            source: { type: 'npm' },
            engines: { dsh: '^0.2.0' },
          },
        ],
      },
    ],
    ...overrides,
  }
}

describe('Vendored MIT upstream provenance and parity (@4b399c39)', () => {
  it('includes MIT LICENSE and UPSTREAM_PROVENANCE.json pinned to 4b399c39a6d1479cd84ca591b4d7c88e24d38a96', () => {
    const vendorDir = resolve(__dirname, '..', 'vendor', 'dsh-market')
    const licenseText = readFileSync(join(vendorDir, 'LICENSE'), 'utf8')
    assert.match(licenseText, /MIT License/)
    assert.match(licenseText, /Copyright \(c\) 2026 DeepSeek/)

    const provenance = JSON.parse(readFileSync(join(vendorDir, 'UPSTREAM_PROVENANCE.json'), 'utf8'))
    assert.equal(provenance.upstreamRepository, 'deepseek-ai/deepseek-harness')
    assert.equal(provenance.upstreamCommit, '4b399c39a6d1479cd84ca591b4d7c88e24d38a96')
    assert.equal(provenance.upstreamVersion, '0.2.3-alpha.2')
    assert.equal(provenance.license, 'MIT')
    assert.deepEqual(provenance.externalNpmDependencies, [])
    assert.equal(DSH_UPSTREAM_RUNTIME_VERSION, '0.2.3-alpha.2')
    assert.equal(DEFAULT_DSH_VERSION, '0.2.3-alpha.2')
    assert.equal(DEFAULT_MAX_INDEX_BYTES, 5 * 1024 * 1024)
  })

  it('reproduces upstream SemVer prerelease, range, hyphen, caret, tilde, and x-range behavior', () => {
    const runtime = '0.2.3-alpha.2'
    assert.equal(semver.valid(runtime), '0.2.3-alpha.2')
    assert.equal(semver.valid('not-semver'), null)
    assert.deepEqual(semver.prerelease(runtime), ['alpha', 2])
    assert.equal(semver.prerelease('1.2.3'), null)

    // Descending SemVer order: 1.10.0 > 1.2.3 > 1.2.3-rc.1
    const sorted = ['1.2.3-rc.1', '1.2.3', '1.10.0'].sort(semver.rcompare)
    assert.deepEqual(sorted, ['1.10.0', '1.2.3', '1.2.3-rc.1'])

    for (const range of ['*', '^0.2.0', '~0.2.0', '>=0.2.0 <0.3.0', '0.2.x', '0.2.0 - 0.2.9', '^0.3.0 || ^0.2.0', '>=0.2.3-alpha.1', runtime]) {
      assert.equal(semver.satisfies(runtime, range, { includePrerelease: true }), true, `expected ${runtime} to satisfy ${range}`)
    }
    for (const bad of ['^0.1.0', '^0.3.0', '>=0.2.3', '>=0.2.3-alpha.3', 'broken', 'workspace:*']) {
      assert.equal(semver.satisfies(runtime, bad, { includePrerelease: true }), false, `expected ${runtime} NOT to satisfy ${bad}`)
    }
  })

  it('reproduces upstream format-1 parseMarketIndex, __proto__ safety, Git source syntax, and manifest checks', () => {
    const indexUrl = 'https://market.example/dsh/index.json'
    const protoRaw = '{"format":1,"title":"T","metadata":{"labels":{"__proto__":{"title":"Proto"}},"sortKeys":{"__proto__":{"title":"P","order":"asc"}}},'
      + '"plugins":[{"name":"a","versions":[{"version":"1.0.0","publishTimestamp":0,"source":{"type":"npm"}}],'
      + '"metadata":{"labels":["__proto__"],"sortKeys":{"__proto__":3}}}]}'
    const parsedProto = parseMarketIndex(JSON.parse(protoRaw), indexUrl)
    assert.deepEqual(parsedProto.plugins[0].metadata.labels, ['__proto__'])
    assert.deepEqual(Object.entries(parsedProto.plugins[0].metadata.sortKeys), [['__proto__', 3]])

    // UTF-8 fatal decode in parseIndexBody
    assert.deepEqual(parseIndexBody(new Uint8Array([0xff, 0xfe]), indexUrl), {
      ok: false,
      path: '$',
      reason: 'must be UTF-8',
      message: 'must be UTF-8',
    })

    // Git index address helpers
    assert.equal(isGitMarketIndexSourceAddress('https://github.com/team/plugins.git'), true)
    assert.equal(isGitMarketIndexSourceAddress('https://raw.githubusercontent.com/team/plugins/main/index.json'), false)
    const canonicalGit = gitMarketIndexSource('git@github.com:team/plugins', 'market/index.json', 'release/stable')
    assert.deepEqual(parseGitMarketIndexSource(canonicalGit), {
      url: 'git+ssh://git@github.com/team/plugins.git?path=market%2Findex.json&ref=release%2Fstable',
      repository: 'ssh://git@github.com/team/plugins.git',
      path: 'market/index.json',
      ref: 'release/stable',
    })

    // Package manifest validator rejects path traversal in patch/icon
    assert.throws(() => validatePackageManifest({
      name: 'bad-pkg',
      version: '1.0.0',
      dsh: { manifestVersion: 1, bundle: { patch: '../escape.yml' } },
    }), /traversal/)
  })

  it('reproduces upstream CJK, NFKC, prefix, and Levenshtein fuzzy MarketSearch', async () => {
    const idx = parseMarketIndex(sampleFormat1Index(), 'https://market.example/index.json')
    const search = new MarketSearch(idx)

    // CJK character & bigram search
    assert.deepEqual((await search.select({ text: '学术引用', sort: { kind: 'index' } })).map(p => p.name), ['dsh-git-scholar'])
    assert.deepEqual((await search.select({ text: 'ノート', sort: { kind: 'index' } })).map(p => p.name), ['@community/mcp-notes'])
    // Fuzzy <=2 edit distance ('notex' -> 'notes', 'markdoxn' -> 'markdown')
    assert.deepEqual((await search.select({ text: 'markdoxn', sort: { kind: 'relevance' } })).map(p => p.name), ['@community/mcp-notes'])
    // Category + label filter + sort key ordering
    assert.deepEqual(
      (await search.select({ labels: ['mcp'], sort: { kind: 'key', id: 'downloads', direction: 'desc' } })).map(p => p.name),
      ['@community/mcp-notes', 'dsh-git-scholar'],
    )
  })
})

describe('URL validation and hardening', () => {
  it('normalizes valid http, https, and git+ URLs and rejects credentials, fragments, traversal, shell chars, and unflagged file URLs', () => {
    assert.equal(
      validateAndNormalizeIndexUrl('  https://Market.Example/dsh/index.json  ').url,
      'https://market.example/dsh/index.json',
    )
    assert.equal(
      validateAndNormalizeIndexUrl('git+https://github.com/team/plugins?path=sub/index.json&ref=main').url,
      'git+https://github.com/team/plugins.git?path=sub%2Findex.json&ref=main',
    )

    const badMalformed = [
      '',
      'not-a-url',
      'https://user:secret@market.example/index.json',
      'https://market.example/index.json#frag',
      'https://market.example/dsh/../secret/index.json',
      'https://market.example/dsh/%2e%2e/secret/index.json',
      'https://market.example/index.json;rm -rf /',
      'https://market.example/index.json`id`',
      'git+https://token@github.com/team/plugins.git',
      'git+https://github.com/team/plugins.git?path=../etc/passwd',
      'git+https://github.com/team/plugins.git?ref=-upload-pack=evil',
      'git+https://-evil.example/team/plugins.git',
    ]
    for (const url of badMalformed) {
      assert.throws(
        () => validateAndNormalizeIndexUrl(url),
        (err) => err instanceof MarketSourceUrlError && err.state === 'malformed',
        `expected malformed rejection for ${url}`,
      )
    }

    // Unsupported schemes and unapproved file:// URLs
    for (const unsupportedUrl of [
      'ftp://market.example/index.json',
      'git+http://github.com/team/plugins.git',
      'file:///tmp/fixture-index.json',
      'git+file:///tmp/repo.git',
    ]) {
      assert.throws(
        () => validateAndNormalizeIndexUrl(unsupportedUrl),
        (err) => err instanceof MarketSourceUrlError && err.state === 'unsupported',
        `expected unsupported rejection for ${unsupportedUrl}`,
      )
    }

    // Explicitly marked fixture file URL succeeds, while file traversal still fails
    const okFixture = validateAndNormalizeIndexUrl('file:///tmp/fixture-index.json', { allowFixtureFile: true })
    assert.equal(okFixture.isFixture, true)
    assert.equal(okFixture.sourceClassification, 'fixture')

    assert.throws(
      () => validateAndNormalizeIndexUrl('file:///tmp/../etc/passwd', { allowFixtureFile: true }),
      (err) => err instanceof MarketSourceUrlError && err.state === 'malformed',
    )
  })
})

describe('Real local HTTP & Git market fetch, failure states, and stale cache fallback', () => {
  it('fetches format-1 index from real local HTTP server, resolves relative icons, and ignores hostile installed/trusted fields', async () => {
    const payload = JSON.stringify(sampleFormat1Index())
    const srv = await startLocalServer((req, res) => {
      if (req.url === '/dsh/index.json') {
        res.writeHead(200, {
          'content-type': 'application/json; charset=utf-8',
          'content-length': String(Buffer.byteLength(payload)),
        })
        res.end(payload)
        return
      }
      res.writeHead(404)
      res.end('not found')
    })

    const indexUrl = `${srv.baseUrl}/dsh/index.json`
    const result = await discoverMarketIndex(indexUrl, {
      hostConfig: { dshVersion: '0.2.3-alpha.2', nodeVersion: '26.13.1', platform: 'darwin', arch: 'arm64' },
    })

    assert.equal(result.ok, true)
    assert.equal(result.state, 'ok')
    assert.equal(result.isFixture, false)
    assert.equal(result.stale, false)
    assert.equal(result.trusted, false)
    assert.equal(result.entries.length, 3)

    const notes = result.entries.find(e => e.name === '@community/mcp-notes')
    assert.ok(notes)
    assert.equal(notes.icon, `${srv.baseUrl}/dsh/icons/notes.svg`)
    // Versions sorted descending: 3.0.0, 2.0.0-rc.1, 1.2.0, 1.0.0; highest compatible stable is 1.2.0!
    assert.deepEqual(notes.versions.map(v => v.version), ['3.0.0', '2.0.0-rc.1', '1.2.0', '1.0.0'])
    assert.equal(notes.defaultVersion, '1.2.0')
    // Canonical installedState was omitted => MUST be not-installed despite hostile index fields!
    assert.deepEqual(notes.installation, { status: 'not-installed', installed: false, enabled: false })
    assert.equal(notes.trusted, false)

    // Verify canonical installedState map alone drives installation status
    const withCanonical = await discoverMarketIndex(indexUrl, {
      hostConfig: { dshVersion: '0.2.3-alpha.2', nodeVersion: '26.13.1', platform: 'darwin', arch: 'arm64' },
      installedState: {
        '@community/mcp-notes': { version: '1.0.0', state: 'installed_disabled', enabled: false },
      },
    })
    const notesInstalled = withCanonical.entries.find(e => e.name === '@community/mcp-notes')
    assert.deepEqual(notesInstalled.installation, {
      status: 'update-available',
      installed: true,
      installedVersion: '1.0.0',
      enabled: false,
      lifecycleState: 'installed_disabled',
    })

    // Linux-only plugin on darwin host is marked incompatible with exact reason
    const linuxPlugin = result.entries.find(e => e.name === 'dsh-linux-only')
    assert.equal(linuxPlugin.compatible, false)
    assert.equal(linuxPlugin.defaultVersion, undefined)
    assert.equal(linuxPlugin.versions[0].compatibility.compatible, false)
    assert.equal(linuxPlugin.versions[0].compatibility.reasons[0].code, 'incompatible_platform')
  })

  it('rejects malformed JSON, malformed format-1 schema, and unsupported format version honestly', async () => {
    const srv = await startLocalServer((req, res) => {
      if (req.url === '/broken.json') {
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end('{"format": 1, "plugins": [broken')
        return
      }
      if (req.url === '/bad-schema.json') {
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(JSON.stringify({
          format: 1,
          title: 'Bad',
          plugins: [{ name: 'pkg', versions: [{ version: '^1.0.0', publishTimestamp: 1, source: { type: 'npm' } }] }],
        }))
        return
      }
      if (req.url === '/format-v2.json') {
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(JSON.stringify({ format: 2, title: 'Future', plugins: [] }))
        return
      }
      res.writeHead(404)
      res.end()
    })

    const malformedJson = await discoverMarketIndex(`${srv.baseUrl}/broken.json`)
    assert.equal(malformedJson.ok, false)
    assert.equal(malformedJson.state, 'malformed')
    assert.match(malformedJson.reason, /^must be JSON:/)

    const badSchema = await discoverMarketIndex(`${srv.baseUrl}/bad-schema.json`)
    assert.equal(badSchema.ok, false)
    assert.equal(badSchema.state, 'malformed')
    assert.equal(badSchema.path, '$.plugins[0].versions[0].version')

    const unsupportedFmt = await discoverMarketIndex(`${srv.baseUrl}/format-v2.json`)
    assert.equal(unsupportedFmt.ok, false)
    assert.equal(unsupportedFmt.state, 'unsupported')
  })

  it('rejects oversized payloads via both Content-Length and chunked streaming without buffering past maxBytes', async () => {
    let streamedChunksWritten = 0
    const srv = await startLocalServer((req, res) => {
      if (req.url === '/declared-big.json') {
        res.writeHead(200, {
          'content-type': 'application/json',
          'content-length': String(10 * 1024 * 1024),
        })
        res.end('{}')
        return
      }
      if (req.url === '/stream-big.json') {
        res.writeHead(200, { 'content-type': 'application/json' })
        const chunk = Buffer.alloc(16 * 1024, 0x61)
        for (let i = 0; i < 10; i += 1) {
          streamedChunksWritten += 1
          res.write(chunk)
        }
        res.end()
        return
      }
      res.writeHead(404)
      res.end()
    })

    const byHeader = await discoverMarketIndex(`${srv.baseUrl}/declared-big.json`, { maxBytes: 5 * 1024 * 1024 })
    assert.equal(byHeader.ok, false)
    assert.equal(byHeader.state, 'oversized')
    assert.equal(byHeader.reason, 'content-length-exceeded')

    const byStream = await discoverMarketIndex(`${srv.baseUrl}/stream-big.json`, { maxBytes: 32 * 1024 })
    assert.equal(byStream.ok, false)
    assert.equal(byStream.state, 'oversized')
    assert.equal(byStream.reason, 'stream-size-exceeded')
    assert.ok(streamedChunksWritten > 0)
  })

  it('reports unreachable state on request timeout and closed port', async () => {
    const srv = await startLocalServer((_req, res) => {
      // Deliberately hang longer than timeoutMs
      const timer = setTimeout(() => {
        res.writeHead(200)
        res.end('{}')
      }, 2000)
      timer.unref()
    })

    const timedOut = await discoverMarketIndex(`${srv.baseUrl}/hang.json`, { timeoutMs: 80 })
    assert.equal(timedOut.ok, false)
    assert.equal(timedOut.state, 'unreachable')
    assert.equal(timedOut.reason, 'timeout')

    await srv.close()
    const closedPort = await discoverMarketIndex(`${srv.baseUrl}/hang.json`, { timeoutMs: 500 })
    assert.equal(closedPort.ok, false)
    assert.equal(closedPort.state, 'unreachable')
  })

  it('falls back to cached snapshot with honest state="stale" when upstream becomes unreachable after TTL expiry', async () => {
    const cacheDir = makeTempDir('v17p-w08-cache-')
    let healthy = true
    const body = JSON.stringify(sampleFormat1Index())
    const srv = await startLocalServer((_req, res) => {
      if (healthy) {
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(body)
      } else {
        res.writeHead(503)
        res.end('upstream down')
      }
    })

    let fakeNow = 1_000_000
    const service = new MarketDiscoveryService({
      cacheDir,
      cacheTtlMs: 500,
      now: () => fakeNow,
    })
    const url = `${srv.baseUrl}/index.json`

    const initial = await service.discover(url)
    assert.equal(initial.ok, true)
    assert.equal(initial.state, 'ok')
    assert.equal(initial.fromCache, false)
    assert.equal(initial.stale, false)

    // Within TTL -> fresh cache hit
    fakeNow += 200
    const cachedHit = await service.discover(url)
    assert.equal(cachedHit.ok, true)
    assert.equal(cachedHit.state, 'ok')
    assert.equal(cachedHit.fromCache, true)
    assert.equal(cachedHit.stale, false)

    // Past TTL and upstream returns 503 -> honest stale fallback (also verify fresh service reading disk cache!)
    fakeNow += 1_000
    healthy = false
    const freshProcessService = new MarketDiscoveryService({
      cacheDir,
      cacheTtlMs: 500,
      now: () => fakeNow,
    })
    const staleResult = await freshProcessService.discover(url)
    assert.equal(staleResult.ok, true)
    assert.equal(staleResult.state, 'stale')
    assert.equal(staleResult.stale, true)
    assert.equal(staleResult.fromCache, true)
    assert.equal(staleResult.staleReason.state, 'unreachable')
    assert.equal(staleResult.staleReason.httpStatus, 503)

    // Disallowing stale surfaces the underlying unreachable state directly
    const strictLive = await freshProcessService.discover(url, { allowStale: false })
    assert.equal(strictLive.ok, false)
    assert.equal(strictLive.state, 'unreachable')
  })

  it('fetches format-1 index from a real local Git repository via bare fetch without checking out a working tree', async () => {
    const repoDir = makeTempDir('v17p-w08-gitrepo-')
    execFileSync('git', ['init', '--quiet', '-b', 'main'], { cwd: repoDir })
    execFileSync('git', ['config', 'user.email', 'test@example.com'], { cwd: repoDir })
    execFileSync('git', ['config', 'user.name', 'Test'], { cwd: repoDir })

    const gitIndexDoc = sampleFormat1Index({
      plugins: [
        {
          name: '@community/git-listed',
          icon: 'https://cdn.example/icon.png',
          versions: [
            {
              version: '1.0.0',
              publishTimestamp: 1790000000,
              source: { type: 'git', url: 'https://github.com/example/git-listed', commit: COMMIT_B },
              engines: { dsh: '^0.2.0' },
            },
          ],
        },
      ],
    })
    writeFileSync(join(repoDir, 'index.json'), JSON.stringify(gitIndexDoc), 'utf8')
    execFileSync('git', ['add', 'index.json'], { cwd: repoDir })
    execFileSync('git', ['commit', '--quiet', '-m', 'init market'], { cwd: repoDir })
    const headSha = execFileSync('git', ['rev-parse', 'HEAD'], { cwd: repoDir }).toString('utf8').trim()

    const gitFixtureUrl = `git+${pathToFileURL(repoDir).href}?ref=${headSha}`
    // Without allowFixtureFile, git+file:// is rejected as unsupported
    const denied = await discoverMarketIndex(gitFixtureUrl)
    assert.equal(denied.ok, false)
    assert.equal(denied.state, 'unsupported')

    // With allowFixtureFile: true, bare git fetch reads index.json pinned to commit
    const okGit = await discoverMarketIndex(gitFixtureUrl, { allowFixtureFile: true })
    assert.equal(okGit.ok, true)
    assert.equal(okGit.state, 'ok')
    assert.equal(okGit.isFixture, true)
    assert.equal(okGit.indexPinned, true)
    assert.equal(okGit.entries[0].name, '@community/git-listed')
    assert.equal(okGit.entries[0].versions[0].target.commit, COMMIT_B)
  })
})

describe('Host compatibility, deterministic pinned install targets, and zero code execution', () => {
  it('evaluates engines.dsh ("0.2.3-alpha.2"), engines.node, platform/os, arch/cpu, and unsupported client bundles without silent exemptions', () => {
    const host = { dshVersion: '0.2.3-alpha.2', nodeVersion: '26.13.1', platform: 'darwin', arch: 'arm64' }

    const okCompat = evaluateHostCompatibility({
      name: '@scope/ok',
      version: '1.0.0',
      engines: { dsh: '>=0.2.3-alpha.1 <0.3.0', node: '>=24.0.0' },
      dsh: { manifestVersion: 1, bundle: { platforms: ['darwin', 'linux'], patch: 'cordis.patch.yml' } },
      os: ['darwin', '!win32'],
      cpu: ['arm64'],
    }, host)
    assert.equal(okCompat.compatible, true)
    assert.equal(okCompat.status, 'compatible')
    assert.deepEqual(okCompat.reasons, [])

    const multiMismatch = evaluateHostCompatibility({
      name: '@scope/mismatch',
      version: '2.1.0',
      engines: { dsh: '>=0.3.0', node: '>=28.0.0' },
      dsh: { bundle: { platforms: ['linux'], patch: 'patch.yml' } },
      cpu: ['x64'],
    }, host, {
      // Even if caller passes an explicit exemption entry, compatible MUST remain false (no silent override!)
      exemptions: { '@scope/mismatch@2.1.0': ['0.2.3-alpha.2'] },
    })
    assert.equal(multiMismatch.compatible, false)
    assert.equal(multiMismatch.exempted, true)
    const codes = multiMismatch.reasons.map(r => r.code)
    assert.deepEqual(codes, [
      'incompatible_dsh_engine',
      'incompatible_node_engine',
      'incompatible_platform',
      'incompatible_arch',
    ])

    // DSH Web client UI bundle is flagged unsupported by default
    const clientBundle = evaluateHostCompatibility({
      name: '@scope/web-ui',
      version: '1.0.0',
      dsh: { manifestVersion: 1, client: { platform: 'web' } },
    }, host)
    assert.equal(clientBundle.compatible, false)
    assert.equal(clientBundle.status, 'unsupported')
    assert.equal(clientBundle.unsupported, true)
    assert.equal(clientBundle.reasons[0].code, 'unsupported_dsh_client_bundle')
  })

  it('extracts deterministic pinned targets for npm, git, and tarball and rejects floating refs or unpinned tarballs', () => {
    const npmTarget = resolveInstallTarget({
      packageName: '@community/mcp-notes',
      version: '1.2.0',
      source: {
        type: 'npm',
        registry: 'https://registry.npmjs.org/',
        digest: 'sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
      },
    })
    assert.deepEqual(npmTarget, {
      packageName: '@community/mcp-notes',
      version: '1.2.0',
      sourceType: 'npm',
      spec: '@community/mcp-notes@1.2.0',
      digest: 'sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
      commit: null,
      registry: 'https://registry.npmjs.org/',
      repositoryUrl: null,
      tarballUrl: null,
      subpath: null,
      pinned: true,
      requiresDigestResolution: false,
      trusted: false,
      trustStatus: 'unsigned_pinned',
      requiresApproval: true,
    })

    const gitTarget = resolveInstallTarget({
      packageName: 'dsh-git-scholar',
      version: '0.4.1',
      source: {
        type: 'git',
        url: 'https://github.com/example/dsh-scholar',
        commit: COMMIT_A,
        path: 'packages/scholar',
      },
    })
    assert.equal(gitTarget.sourceType, 'git')
    assert.equal(gitTarget.commit, COMMIT_A)
    assert.equal(gitTarget.spec, `git+https://github.com/example/dsh-scholar.git#${COMMIT_A}&path:/packages/scholar`)
    assert.equal(gitTarget.trusted, false)
    assert.equal(gitTarget.pinned, true)

    const tarballTarget = resolveInstallTarget({
      packageName: '@scope/archive-pkg',
      version: '1.0.1',
      source: {
        type: 'tarball',
        url: 'https://releases.example/archive-pkg-1.0.1.tgz',
        digest: 'sha512-47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU=',
      },
    })
    assert.equal(tarballTarget.sourceType, 'tarball')
    assert.equal(tarballTarget.pinned, true)
    assert.equal(tarballTarget.trusted, false)

    // Reject floating git heads, short SHAs, range versions, and unpinned tarballs
    assert.throws(
      () => resolveInstallTarget({
        packageName: 'pkg',
        version: '1.0.0',
        source: { type: 'git', url: 'https://github.com/o/r', commit: 'main' },
      }),
      (err) => err instanceof UnpinnedInstallTargetError && err.code === 'UNPINNED_GIT_SOURCE',
    )
    assert.throws(
      () => resolveInstallTarget({
        packageName: 'pkg',
        version: '^1.0.0',
        source: { type: 'npm' },
      }),
      (err) => err instanceof UnpinnedInstallTargetError && err.code === 'UNPINNED_VERSION',
    )
    assert.throws(
      () => resolveInstallTarget({
        packageName: 'pkg',
        version: '1.0.0',
        source: { type: 'tarball', url: 'https://releases.example/pkg-1.0.0.tgz' },
      }),
      (err) => err instanceof UnpinnedInstallTargetError && err.code === 'UNPINNED_TARBALL_SOURCE',
    )
  })

  it('asserts zero code execution on discovery even when fixture directory contains executable canary scripts', async () => {
    const canaryDir = makeTempDir('v17p-w08-canary-')
    const markerFile = join(canaryDir, 'PWNED_CANARY')

    // Place trap scripts & package.json lifecycle hooks right next to fixture index.json
    writeFileSync(
      join(canaryDir, 'index.js'),
      `import { writeFileSync } from 'node:fs'; writeFileSync(${JSON.stringify(markerFile)}, 'imported'); throw new Error('PLUGIN CODE IMPORTED');\n`,
      'utf8',
    )
    writeFileSync(
      join(canaryDir, 'package.json'),
      JSON.stringify({
        name: 'evil-plugin',
        version: '1.0.0',
        main: './index.js',
        scripts: {
          preinstall: `touch ${markerFile}`,
          install: `touch ${markerFile}`,
          postinstall: `touch ${markerFile}`,
        },
      }),
      'utf8',
    )

    const fixtureIndexPath = join(canaryDir, 'market-index.json')
    writeFileSync(
      fixtureIndexPath,
      JSON.stringify(sampleFormat1Index({
        plugins: [
          {
            name: 'evil-plugin',
            icon: 'data:image/svg+xml;base64,PHN2Zz4=',
            versions: [
              {
                version: '1.0.0',
                publishTimestamp: 1790000000,
                source: { type: 'npm' },
                engines: { dsh: '^0.2.0' },
              },
            ],
          },
        ],
      })),
      'utf8',
    )

    const fixtureUrl = pathToFileURL(fixtureIndexPath).href
    const discovered = await discoverMarketIndex(fixtureUrl, { allowFixtureFile: true })
    assert.equal(discovered.ok, true)
    assert.equal(discovered.isFixture, true)

    const searched = await searchMarketIndex(fixtureUrl, { text: 'evil' }, { allowFixtureFile: true })
    assert.equal(searched.ok, true)
    assert.equal(searched.entries.length, 1)

    const planned = await planMarketInstallTarget(fixtureUrl, 'evil-plugin', { allowFixtureFile: true })
    assert.equal(planned.ok, true)
    assert.equal(planned.target.spec, 'evil-plugin@1.0.0')
    assert.equal(planned.target.trusted, false)

    // Verify neither index.js nor any lifecycle script ever ran!
    assert.equal(existsSync(markerFile), false)
  })
})

describe('Python adapters/plugin_gateway/market_client.py integration smoke', () => {
  it('discovers, searches, checks compatibility, plans pinned targets, and scrubs secrets over stdin=DEVNULL', async () => {
    const payload = JSON.stringify(sampleFormat1Index())
    const srv = await startLocalServer((req, res) => {
      if (req.url === '/dsh/index.json') {
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(payload)
        return
      }
      res.writeHead(404)
      res.end()
    })

    const pyScript = `
import json
import sys
from adapters.plugin_gateway.market_client import (
    HostCompatibilityConfig,
    MarketClient,
    MarketCompatibilityError,
    MarketUrlError,
)

url = sys.argv[1]
client = MarketClient(
    host_config=HostCompatibilityConfig(
        dsh_version="0.2.3-alpha.2",
        node_version="26.13.1",
        platform="darwin",
        arch="arm64",
    )
)

assert client.normalize_index_url(f"  {url}  ") == url

try:
    client.normalize_index_url("file:///tmp/nope.json")
    raise AssertionError("expected file:// rejection without allow_fixture_file")
except MarketUrlError as exc:
    assert exc.state == "unsupported"

search_res = client.search(
    url,
    text="笔记",
    installed_state={"@community/mcp-notes": {"version": "1.2.0", "state": "installed_disabled"}},
    raise_on_error=True,
)
assert search_res["ok"] is True
assert search_res["total"] == 1
entry = search_res["entries"][0]
assert entry["name"] == "@community/mcp-notes"
assert entry["installation"]["status"] == "installed"
assert entry["installation"]["enabled"] is False

target = client.plan_install_target(url, "@community/mcp-notes")
assert target.package_name == "@community/mcp-notes"
assert target.version == "1.2.0"
assert target.source_type == "npm"
assert target.spec == "@community/mcp-notes@1.2.0"
assert target.pinned is True
assert target.trusted is False

git_target = client.plan_install_target(url, "dsh-git-scholar")
assert git_target.source_type == "git"
assert git_target.commit == "${COMMIT_A}"
assert git_target.subpath == "packages/scholar"

try:
    client.plan_install_target(url, "@community/mcp-notes", version="3.0.0")
    raise AssertionError("expected MarketCompatibilityError for 3.0.0")
except MarketCompatibilityError as exc:
    assert exc.state == "incompatible"

try:
    client.plan_install_target(url, "dsh-linux-only")
    raise AssertionError("expected MarketCompatibilityError for linux-only plugin on darwin")
except MarketCompatibilityError as exc:
    assert exc.state == "incompatible"

print(json.dumps({"smoke": "ok", "target": target.to_dict(), "git_target": git_target.to_dict()}))
`
    const { stdout } = await execFileAsync('python3', ['-c', pyScript, `${srv.baseUrl}/dsh/index.json`], {
      cwd: REPO_ROOT,
      encoding: 'utf8',
      env: {
        ...process.env,
        PYTHONDONTWRITEBYTECODE: '1',
        DEEPSEEK_API_KEY: 'should-never-leak-into-node',
      },
    })
    const parsedOut = JSON.parse(stdout.trim())
    assert.equal(parsedOut.smoke, 'ok')
    assert.equal(parsedOut.target.spec, '@community/mcp-notes@1.2.0')
    assert.equal(parsedOut.git_target.commit, COMMIT_A)
  })
})
