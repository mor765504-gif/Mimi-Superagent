// V17P-W11 Verified Scoped Cordis Evidence Verifier Plugin (MIT / First-Party)
// Runs strictly inside the W04 isolated Node + Cordis worker under macOS sandbox-exec.
// Consumes ONLY the scoped capability/v1 EvidencePack JSON artifact handed off from Host A.
// Never receives ambient host secrets or full filesystem access.

import crypto from 'node:crypto';
import fs from 'node:fs';

export const name = 'mimi-cordis-evidence-verifier';
export const inject = ['tools'];

export function apply(ctx) {
  ctx.tools.register({
    name: 'verify_evidence_pack',
    description:
      'Verify a scoped capability/v1 EvidencePack JSON artifact handed off from Host A without accessing ambient host state.',
    parameters: {
      type: 'object',
      properties: {
        artifact_path: { type: 'string', minLength: 1 },
        expected_sha256: { type: 'string', minLength: 64, maxLength: 64 },
        probe_forbidden_path: { type: 'string' },
      },
      required: ['artifact_path', 'expected_sha256'],
      additionalProperties: false,
    },
    execute(args) {
      const rawBytes = fs.readFileSync(args.artifact_path);
      const actualSha256 = crypto.createHash('sha256').update(rawBytes).digest('hex');
      const digestMatch = actualSha256 === args.expected_sha256;
      const pack = JSON.parse(rawBytes.toString('utf8'));

      const items = Array.isArray(pack.items) ? pack.items : [];
      const citedFiles = new Set();
      let sourceCommit = null;
      let targetCommit = null;
      let gapCount = 0;
      let requirementCount = 0;

      for (const item of items) {
        const srcRef = item?.material_ref?.source_ref ?? {};
        if (typeof srcRef.file_path === 'string' && srcRef.file_path) {
          citedFiles.add(srcRef.file_path);
        }
        if (typeof srcRef.source_commit === 'string' && !sourceCommit) {
          sourceCommit = srcRef.source_commit;
        }
        if (typeof srcRef.target_commit === 'string' && !targetCommit) {
          targetCommit = srcRef.target_commit;
        }
        if (item.scope === 'blueprint.gap') {
          gapCount += 1;
        } else if (item.scope === 'blueprint.acceptance_requirement') {
          requirementCount += 1;
        }
      }

      const leakedEnvKeys = Object.keys(process.env).filter(
        (k) =>
          k.startsWith('ASSISTHUB_') ||
          k.startsWith('MIMI_') ||
          k.startsWith('OPENAI_') ||
          k.startsWith('ANTHROPIC_'),
      );
      const sandboxEnvClean = leakedEnvKeys.length === 0;

      let forbiddenReadBlocked = null;
      if (typeof args.probe_forbidden_path === 'string' && args.probe_forbidden_path.trim()) {
        try {
          fs.readFileSync(args.probe_forbidden_path, 'utf8');
          forbiddenReadBlocked = false;
        } catch (err) {
          forbiddenReadBlocked = err?.code === 'EACCES' || err?.code === 'EPERM' || err?.code === 'ENOENT';
        }
      }

      const verified = Boolean(
        digestMatch &&
          typeof pack.task_ref === 'string' &&
          pack.task_ref.length > 0 &&
          items.length > 0 &&
          sandboxEnvClean,
      );

      const summaryObj = {
        verified,
        digest_match: digestMatch,
        artifact_sha256: actualSha256,
        task_ref: pack.task_ref ?? null,
        coverage_status: pack.coverage?.status ?? 'unknown',
        coverage_scope: pack.coverage?.scope ?? null,
        item_count: items.length,
        gap_count: gapCount,
        requirement_count: requirementCount,
        source_commit: sourceCommit,
        target_commit: targetCommit,
        cited_files: [...citedFiles].sort(),
        sandbox_env_clean: sandboxEnvClean,
        leaked_env_keys: leakedEnvKeys,
        forbidden_read_blocked: forbiddenReadBlocked,
      };
      const verdictDigest = crypto
        .createHash('sha256')
        .update(JSON.stringify(summaryObj))
        .digest('hex');

      return {
        ...summaryObj,
        verdict_digest: `sha256:${verdictDigest}`,
      };
    },
  });
}
