"""Tests for W05 text & image ranking: RRF, CJK/model matching, dedup, diversity, and entity safety."""
import unittest

from adapters.search_evidence.image_ranking import phash_distance, rank_images
from adapters.search_evidence.ranking import authorized, rank_candidates

STAMP = '2026-11-25T12:00:00+00:00'


def host(**extra):
    ctx = {
        'owner_ref': 'owner-w05',
        'task_ref': 'task-w05',
        'scope': {'access': 'public'},
        'as_of': STAMP,
    }
    ctx.update(extra)
    return ctx


def img_candidate(
    image_url='https://nac.cuhk.edu.hk/photos/chih-hsing-ext.jpg',
    source_url='https://nac.cuhk.edu.hk/hostels/chih-hsing',
    *,
    title='新亚书院知行楼外观',
    caption='香港中文大学新亚书院知行楼学生宿舍正立面',
    alt='知行楼外观',
    entity_hint=None,
    visual_category=None,
    width=1200,
    height=800,
    provider='searxng_images',
    engine='google',
    provider_rank=1,
    query='新亚书院知行楼',
    retrieved_at=STAMP,
    occurrences=None,
    byte_sha256=None,
    phash=None,
    visual_verified=False,
    license_str=None,
    thumbnail_url=None,
    **extra,
):
    row = {
        'kind': 'image',
        'image_url': image_url,
        'source_url': source_url,
        'thumbnail_url': thumbnail_url,
        'title': title,
        'caption': caption,
        'alt': alt,
        'entity_hint': entity_hint,
        'visual_category': visual_category,
        'width': width,
        'height': height,
        'license': license_str,
        'provider': provider,
        'engine': engine,
        'provider_rank': provider_rank,
        'query': query,
        'retrieved_at': retrieved_at,
        'occurrences': list(occurrences) if occurrences is not None else [],
        'byte_sha256': byte_sha256,
        'phash': phash,
        'visual_verified': visual_verified,
    }
    row.update(extra)
    return row


class TextRankingEnhancementTests(unittest.TestCase):
    def test_cjk_contiguous_compound_and_ngram_matching_beats_scattered_chars(self):
        rows = [
            {
                'url': 'https://nac.cuhk.edu.hk/chih-hsing',
                'title': '香港中文大学新亚书院知行楼学生宿舍简介',
                'snippet': '知行楼为新亚书院宿生提供双人间室内环境与公共交谊厅。',
                'access': 'public',
            },
            {
                'url': 'https://other.example.org/notice',
                'title': '新亚洲设计院通知行政大楼维护',
                'snippet': '室内空调与宿舍区施工通知。',
                'access': 'public',
            },
            {
                'url': 'https://shaw.cuhk.edu.hk/hostel',
                'title': '香港中文大学逸夫书院学生宿舍',
                'snippet': '逸夫书院国楙楼宿舍室内环境介绍。',
                'access': 'public',
            },
        ]
        ranked = rank_candidates('新亚书院知行楼宿舍室内环境', rows, host_ctx=host())
        self.assertEqual(ranked[0]['candidate']['url'], 'https://nac.cuhk.edu.hk/chih-hsing')
        self.assertGreater(ranked[0]['components']['structure'], ranked[1]['components']['structure'])
        self.assertGreater(ranked[0]['score'], ranked[1]['score'] * 1.5)
        # Wrong college/hall ('逸夫书院'/'国楙楼') is damped below non-conflicting or exact match
        self.assertEqual(ranked[-1]['candidate']['url'], 'https://shaw.cuhk.edu.hk/hostel')
        for item in ranked:
            self.assertAlmostEqual(item['score'], sum(item['contributions'].values()))

    def test_english_model_aliases_acronyms_and_wrong_generation_damping(self):
        rows = [
            {
                'url': 'https://audio.example.com/xm4',
                'title': 'Sony WH-1000XM4 Wireless Noise Cancelling Headphones Review',
                'snippet': 'Sony WH-1000XM4 wireless headphones noise cancelling battery test.',
                'access': 'public',
            },
            {
                'url': 'https://audio.example.com/xm5-compact',
                'title': 'Sony WH1000XM5 Wireless Headphones',
                'snippet': 'Full review of the WH 1000XM5 headband and ANC.',
                'access': 'public',
            },
            {
                'url': 'https://audio.example.com/wf-xm5',
                'title': 'Sony WF-1000XM5 Wireless Earbuds Review',
                'snippet': 'Sony WF-1000XM5 wireless noise cancelling earbuds.',
                'access': 'public',
            },
        ]
        ranked = rank_candidates('Sony WH-1000XM5 wireless noise cancelling', rows, host_ctx=host())
        self.assertEqual(ranked[0]['candidate']['url'], 'https://audio.example.com/xm5-compact')
        self.assertGreater(ranked[0]['score'], ranked[1]['score'] * 2.0)

    def test_acronym_and_bilingual_policy_aliases_match(self):
        rows = [
            {
                'url': 'https://nac.cuhk.edu.hk/en/hostel',
                'title': 'The Chinese University of Hong Kong - Chih Hsing Hall',
                'snippet': 'Undergraduate hostel at New Asia College.',
                'access': 'public',
            },
            {
                'url': 'https://unrelated.example.org/hall',
                'title': 'City Concert Hall Schedule',
                'snippet': 'Music events this month.',
                'access': 'public',
            },
        ]
        ranked = rank_candidates(
            'CUHK 知行楼',
            rows,
            host_ctx=host(),
            policy={'aliases': {'知行楼': ['Chih Hsing Hall']}},
        )
        self.assertEqual(ranked[0]['candidate']['url'], 'https://nac.cuhk.edu.hk/en/hostel')
        self.assertGreater(ranked[0]['components']['structure'], 0.5)


class ImageAuthorizationAndURLTests(unittest.TestCase):
    def test_host_authorization_enforced_before_scoring_or_clustering(self):
        sha = 'a' * 64
        pub = img_candidate(
            image_url='https://nac.cuhk.edu.hk/pub.jpg',
            source_url='https://nac.cuhk.edu.hk/page',
            byte_sha256=sha,
        )
        priv_unauth = img_candidate(
            image_url='https://nac.cuhk.edu.hk/secret.jpg',
            source_url='https://nac.cuhk.edu.hk/secret-page',
            title='Private secret dorm',
            byte_sha256=sha,
            access='private',
            owner_ref='other-owner',
            access_scope='scope-secret',
        )
        nested_priv = img_candidate(
            image_url='https://nac.cuhk.edu.hk/nested.jpg',
            access='public',
            material_ref={'source_ref': {'access': 'private', 'owner_ref': 'other-owner', 'access_scope': 's'}},
        )

        # Missing owner_ref rejects everything
        self.assertEqual(rank_images('新亚书院知行楼', [pub], host_ctx={}), [])

        # Unauthorized private candidate never leaks into occurrences even with identical byte_sha256
        ranked = rank_images('新亚书院知行楼', [priv_unauth, nested_priv, pub], host_ctx=host())
        self.assertEqual(len(ranked), 1)
        self.assertEqual(ranked[0]['image_url'], 'https://nac.cuhk.edu.hk/pub.jpg')
        self.assertNotIn('secret', str(ranked))

        # Explicitly granted private candidate for matching owner + scope is allowed
        own_priv = img_candidate(
            image_url='https://nac.cuhk.edu.hk/own-private.jpg',
            access='private',
            owner_ref='owner-w05',
            access_scope=' hostel-internal ',
        )
        self.assertFalse(authorized(own_priv, host()))
        self.assertEqual(
            len(rank_images('知行楼', [own_priv], host_ctx=host(allowed_access_scopes=(' hostel-internal ',)))),
            1,
        )

    def test_url_normalization_strips_only_known_tracking_params_and_rejects_unsafe(self):
        c1 = img_candidate(
            image_url='HTTPS://NAC.CUHK.EDU.HK:443/img/dorm.jpg?width=1200&utm_source=x&fbclid=1&gclid=2&msclkid=3&dclid=4&angle=front#fig1',
            source_url='https://nac.cuhk.edu.hk/hostels?page=2&utm_campaign=fall#top',
            thumbnail_url='http://127.0.0.1/unsafe-thumb.jpg',
        )
        c2 = img_candidate(
            image_url='https://nac.cuhk.edu.hk/img/dorm.jpg?width=800&angle=front',
            source_url='https://nac.cuhk.edu.hk/hostels?page=2',
        )
        unsafe = img_candidate(image_url='http://127.0.0.1/internal.jpg')

        ranked = rank_images('知行楼', [c1, c2, unsafe], host_ctx=host())
        # width=1200 and width=800 are preserved content parameters, so they stay 2 distinct URLs
        self.assertEqual(len(ranked), 2)
        urls = {r['image_url'] for r in ranked}
        self.assertIn('https://nac.cuhk.edu.hk/img/dorm.jpg?angle=front&width=1200', urls)
        self.assertIn('https://nac.cuhk.edu.hk/img/dorm.jpg?angle=front&width=800', urls)
        for r in ranked:
            self.assertEqual(r['source_url'], 'https://nac.cuhk.edu.hk/hostels?page=2')
            self.assertIsNone(r['thumbnail_url'])

    def test_visual_verified_honestly_false_unless_verified_under_host_grant(self):
        untrusted_claim = img_candidate(visual_verified=True)
        ranked_default = rank_images('知行楼', [untrusted_claim], host_ctx=host())
        self.assertFalse(ranked_default[0]['visual_verified'])

        ranked_granted = rank_images(
            '知行楼',
            [untrusted_claim, img_candidate(image_url='https://nac.cuhk.edu.hk/unchecked.jpg', visual_verified=False)],
            host_ctx=host(allow_visual_verification=True),
        )
        by_url = {r['image_url']: r['visual_verified'] for r in ranked_granted}
        self.assertTrue(by_url['https://nac.cuhk.edu.hk/photos/chih-hsing-ext.jpg'])
        self.assertFalse(by_url['https://nac.cuhk.edu.hk/unchecked.jpg'])

        # Host-granted vision_verifier runs on public rows, but never on private rows without allow_external_ranking
        seen = []
        def verifier(q, row):
            seen.append(row['image_url'])
            return 'verified-ok' in row['image_url']

        priv_row = img_candidate(
            image_url='https://nac.cuhk.edu.hk/verified-ok-priv.jpg',
            access='private',
            owner_ref='owner-w05',
            access_scope='s1',
        )
        pub_row = img_candidate(image_url='https://nac.cuhk.edu.hk/verified-ok-pub.jpg')
        res = rank_images(
            '知行楼',
            [priv_row, pub_row],
            host_ctx=host(allow_visual_verification=True, allowed_access_scopes=('s1',)),
            policy={'vision_verifier': verifier},
        )
        res_by_url = {r['image_url']: r['visual_verified'] for r in res}
        self.assertEqual(seen, ['https://nac.cuhk.edu.hk/verified-ok-pub.jpg'])
        self.assertTrue(res_by_url['https://nac.cuhk.edu.hk/verified-ok-pub.jpg'])
        self.assertFalse(res_by_url['https://nac.cuhk.edu.hk/verified-ok-priv.jpg'])

    def test_keep_params_and_invalid_policy_validation(self):
        c = img_candidate(image_url='https://nac.cuhk.edu.hk/img.jpg?utm_content=edition-b&utm_source=x')
        kept = rank_images('知行楼', [c], host_ctx=host(), policy={'keep_params': ('utm_content',)})
        self.assertEqual(kept[0]['image_url'], 'https://nac.cuhk.edu.hk/img.jpg?utm_content=edition-b')
        for bad_policy in (
            {'weights': {'unknown_key': 0.1}},
            {'weights': {'rrf': -0.1}},
            {'weights': {'rrf': True}},
            {'rrf_k': 0},
            {'phash_max_distance': 99},
            {'authority_by_domain': {'nac.cuhk.edu.hk': 1.5}},
        ):
            with self.subTest(policy=bad_policy), self.assertRaises(ValueError):
                rank_images('知行楼', [c], host_ctx=host(), policy=bad_policy)


class ImageDedupAndClusteringTests(unittest.TestCase):
    def test_exact_byte_sha256_dedup_separate_from_phash_and_retains_all_occurrences(self):
        exact_sha = 'b' * 64
        # Two completely different URLs with identical byte_sha256 -> merged into 1 candidate
        orig = img_candidate(
            image_url='https://nac.cuhk.edu.hk/photos/chih-hsing-1.jpg?utm_medium=social',
            source_url='https://nac.cuhk.edu.hk/hostels/chih-hsing',
            title='新亚书院知行楼外观原图',
            caption='香港中文大学新亚书院知行楼正门与草坪实景',
            provider='page_extract',
            engine=None,
            provider_rank=1,
            byte_sha256=exact_sha,
            phash='f0c8a4b29183e710',
            width=1600,
            height=1200,
            license_str='CC-BY-4.0',
        )
        mirror = img_candidate(
            image_url='https://mirror.example.com/uploads/copy_99.jpg',
            source_url='https://mirror.example.com/post/123',
            title='知行楼',
            caption='',
            provider='searxng_images',
            engine='bing',
            provider_rank=2,
            byte_sha256=exact_sha,
            phash=None,
            width=1600,
            height=1200,
        )
        # Resized/recompressed near-duplicate: DIFFERENT byte_sha256, 1-bit pHash distance (0x...10 vs 0x...11)
        resized = img_candidate(
            image_url='https://forum.example.org/thumb/chih-hsing-small.webp',
            source_url='https://forum.example.org/thread/88',
            title='知行楼外观缩略图',
            caption='新亚书院知行楼外景转载',
            provider='searxng_images',
            engine='brave',
            provider_rank=3,
            byte_sha256='c' * 64,
            phash='f0c8a4b29183e711',
            width=640,
            height=480,
        )
        self.assertEqual(phash_distance('f0c8a4b29183e710', 'f0c8a4b29183e711'), 1)

        ranked = rank_images('新亚书院知行楼外观', [mirror, resized, orig], host_ctx=host())
        # 3 inputs -> 2 outputs (orig+mirror exact-merged; resized kept separate in same pHash cluster)
        self.assertEqual(len(ranked), 2)

        rep, sec = ranked[0], ranked[1]
        self.assertTrue(rep['is_representative'])
        self.assertFalse(sec['is_representative'])
        self.assertIsNotNone(rep['cluster_id'])
        self.assertEqual(rep['cluster_id'], sec['cluster_id'])

        # Primary original URL & metadata selected over sparse mirror
        self.assertEqual(rep['image_url'], 'https://nac.cuhk.edu.hk/photos/chih-hsing-1.jpg')
        self.assertEqual(rep['license'], 'CC-BY-4.0')
        self.assertEqual(rep['byte_sha256'], exact_sha)
        self.assertEqual(sec['byte_sha256'], 'c' * 64)

        # Representative preserves ALL 3 provenance occurrences across exact merge + pHash cluster
        occ_sources = {o['source_url'] for o in rep['occurrences']}
        self.assertEqual(
            occ_sources,
            {
                'https://nac.cuhk.edu.hk/hostels/chih-hsing',
                'https://mirror.example.com/post/123',
                'https://forum.example.org/thread/88',
            },
        )
        # Secondary retains its own distinct provenance without fabricating exact byte identity
        self.assertEqual([o['source_url'] for o in sec['occurrences']], ['https://forum.example.org/thread/88'])

        # Optional representatives_only filter returns strictly unique cluster representatives
        reps_only = rank_images(
            '新亚书院知行楼外观',
            [mirror, resized, orig],
            host_ctx=host(),
            policy={'representatives_only': True},
        )
        self.assertEqual(len(reps_only), 1)
        self.assertEqual(len(reps_only[0]['occurrences']), 3)

    def test_distinct_angles_and_product_versions_never_merge_even_with_close_phash(self):
        # Studio renders on white background with 1-bit pHash difference:
        # 1) Front view vs Side view of WH-1000XM5
        # 2) Front view of WH-1000XM4 (previous generation!)
        xm5_front = img_candidate(
            image_url='https://audio.example.com/xm5-front.jpg',
            source_url='https://audio.example.com/wh-1000xm5',
            title='Sony WH-1000XM5 Front View',
            caption='Sony WH-1000XM5 wireless headphones front studio shot',
            alt='WH-1000XM5 front',
            visual_category='product',
            phash='a1b2c3d4e5f60000',
            byte_sha256='1' * 64,
            provider_rank=1,
            query='Sony WH-1000XM5',
        )
        xm5_side = img_candidate(
            image_url='https://audio.example.com/xm5-side.jpg',
            source_url='https://audio.example.com/wh-1000xm5',
            title='Sony WH-1000XM5 Side Profile View',
            caption='Sony WH-1000XM5 side earcup profile',
            alt='WH-1000XM5 side',
            visual_category='product',
            phash='a1b2c3d4e5f60001',
            byte_sha256='2' * 64,
            provider_rank=2,
            query='Sony WH-1000XM5',
        )
        xm5_folded = img_candidate(
            image_url='https://audio.example.com/xm5-folded.jpg',
            source_url='https://audio.example.com/wh-1000xm5',
            title='Sony WH-1000XM5 Folded Case View',
            caption='Sony WH-1000XM5 folded in carrying case',
            alt='WH-1000XM5 folded',
            visual_category='product',
            phash='a1b2c3d4e5f60002',
            byte_sha256='3' * 64,
            provider_rank=3,
            query='Sony WH-1000XM5',
        )
        xm4_front = img_candidate(
            image_url='https://audio.example.com/xm4-front.jpg',
            source_url='https://audio.example.com/wh-1000xm4',
            title='Sony WH-1000XM4 Front View',
            caption='Sony WH-1000XM4 wireless headphones front studio shot',
            alt='WH-1000XM4 front',
            visual_category='product',
            phash='a1b2c3d4e5f60004',
            byte_sha256='4' * 64,
            provider_rank=1,
            query='Sony WH-1000XM5',
        )

        ranked = rank_images('Sony WH-1000XM5', [xm4_front, xm5_front, xm5_side, xm5_folded], host_ctx=host())
        self.assertEqual(len(ranked), 4)
        # Every distinct angle & generation keeps its own cluster_id and is_representative=True
        self.assertTrue(all(r['is_representative'] for r in ranked))
        self.assertEqual(len({r['cluster_id'] for r in ranked}), 4)
        # All three valid WH-1000XM5 angles rank strictly above wrong-generation WH-1000XM4
        self.assertEqual(ranked[-1]['image_url'], 'https://audio.example.com/xm4-front.jpg')
        self.assertLess(ranked[-1]['contributions']['mismatch_penalty'], 0)

    def test_cjk_multi_angle_and_conflicting_byte_sha256_on_same_url_not_merged(self):
        # Same canonical URL retrieved at two different times with different byte_sha256 -> NOT merged
        v1 = img_candidate(
            image_url='https://nac.cuhk.edu.hk/live.jpg?utm_source=a',
            title='新亚书院知行楼正面外观',
            byte_sha256='1' * 64,
            phash='1122334455667700',
        )
        v2 = img_candidate(
            image_url='https://nac.cuhk.edu.hk/live.jpg?utm_source=b',
            title='新亚书院知行楼背面外观',
            byte_sha256='2' * 64,
            phash='1122334455667701',
        )
        ranked = rank_images('新亚书院知行楼外观', [v1, v2], host_ctx=host())
        self.assertEqual(len(ranked), 2)
        self.assertNotEqual(ranked[0]['cluster_id'], ranked[1]['cluster_id'])
        self.assertTrue(all(r['is_representative'] for r in ranked))

    def test_cjk_consumer_electronics_generation_and_tier_disambiguation(self):
        xm13_8k = img_candidate(
            image_url='https://phone.example.com/mi13ultra-8k.jpg',
            title='小米 13 Ultra 官方高清渲染图',
            caption='小米13 Ultra 徕卡四摄外观',
            alt='小米13 Ultra',
            width=7680,
            height=4320,
            provider_rank=1,
        )
        xm14_pro_4k = img_candidate(
            image_url='https://phone.example.com/mi14pro-4k.jpg',
            title='小米 14 Pro 钛金属版',
            caption='小米14 Pro 正面与背面外观',
            alt='小米14 Pro',
            width=3840,
            height=2160,
            provider_rank=1,
        )
        xm14_ultra = img_candidate(
            image_url='https://phone.example.com/mi14ultra.jpg',
            title='小米 14 Ultra 实拍图',
            caption='小米14 Ultra 专业摄影套装外观',
            alt='小米14 Ultra',
            width=800,
            height=600,
            provider_rank=6,
        )
        ranked = rank_images('小米14 Ultra 外观', [xm13_8k, xm14_pro_4k, xm14_ultra], host_ctx=host())
        self.assertEqual(ranked[0]['image_url'], 'https://phone.example.com/mi14ultra.jpg')
        for wrong in ranked[1:]:
            self.assertEqual(wrong['components']['mismatch_penalty'], 1.0)
            self.assertLess(wrong['score'], 0)


class ImageRRFVisualDiversityAndEntityTests(unittest.TestCase):
    def test_rrf_multi_engine_consensus_beats_single_engine_and_ignores_same_engine_syndication(self):
        # Consensus image ranked #2 in Google + #2 in Bing + #2 in Wikimedia
        consensus = img_candidate(
            image_url='https://nac.cuhk.edu.hk/consensus.jpg',
            source_url='https://nac.cuhk.edu.hk/chih-hsing',
            title='新亚书院知行楼',
            caption='新亚书院知行楼宿舍',
            occurrences=[
                {'provider': 'searxng_images', 'engine': 'google', 'query': '新亚书院知行楼',
                 'source_url': 'https://nac.cuhk.edu.hk/chih-hsing', 'provider_rank': 2, 'retrieved_at': STAMP},
                {'provider': 'searxng_images', 'engine': 'bing', 'query': '新亚书院知行楼',
                 'source_url': 'https://nac.cuhk.edu.hk/chih-hsing', 'provider_rank': 2, 'retrieved_at': STAMP},
                {'provider': 'searxng_images', 'engine': 'wikimedia', 'query': '新亚书院知行楼',
                 'source_url': 'https://nac.cuhk.edu.hk/chih-hsing', 'provider_rank': 2, 'retrieved_at': STAMP},
            ],
            provider_rank=2,
        )
        # Single-engine #1 with 4 syndicated copies all in Bing (ranks 1, 2, 3, 4)
        syndicated_single = img_candidate(
            image_url='https://repost1.example.com/single.jpg',
            source_url='https://repost1.example.com/a',
            title='新亚书院知行楼',
            caption='新亚书院知行楼宿舍',
            occurrences=[
                {'provider': 'searxng_images', 'engine': 'bing', 'query': '新亚书院知行楼',
                 'source_url': f'https://repost{i}.example.com/a', 'provider_rank': i, 'retrieved_at': STAMP}
                for i in range(1, 5)
            ],
            provider_rank=1,
        )

        ranked = rank_images('新亚书院知行楼', [syndicated_single, consensus], host_ctx=host())
        self.assertEqual(ranked[0]['image_url'], 'https://nac.cuhk.edu.hk/consensus.jpg')
        self.assertGreater(ranked[0]['components']['rrf'], ranked[1]['components']['rrf'])
        self.assertEqual(len(ranked[0]['explanation']['rrf_streams']), 3)
        # 4 Bing reposts collapse to a single 'searxng_images:bing' RRF stream
        self.assertEqual(len(ranked[1]['explanation']['rrf_streams']), 1)

    def test_visual_category_diversity_without_hard_domain_caps_and_syndication_discount(self):
        # All 4 valid photos come from the SAME primary producer domain (nac.cuhk.edu.hk)
        ext_1 = img_candidate(
            image_url='https://nac.cuhk.edu.hk/photos/ext1.jpg',
            source_url='https://nac.cuhk.edu.hk/hostels/chih-hsing',
            title='新亚书院知行楼大楼外观',
            caption='知行楼正立面外景',
            visual_category='exterior',
            provider_rank=1,
        )
        ext_2 = img_candidate(
            image_url='https://nac.cuhk.edu.hk/photos/ext2.jpg',
            source_url='https://nac.cuhk.edu.hk/hostels/chih-hsing',
            title='新亚书院知行楼大楼外观二',
            caption='知行楼正立面外景另一张',
            visual_category='exterior',
            provider_rank=2,
        )
        # Syndicated copy of ext_1 text/filename on another domain (without byte hash)
        ext_repost = img_candidate(
            image_url='https://scraper-blog.example.com/mirror/ext1.jpg',
            source_url='https://scraper-blog.example.com/cuhk-dorms',
            title='新亚书院知行楼大楼外观',
            caption='知行楼正立面外景',
            visual_category='exterior',
            provider_rank=2,
        )
        interior = img_candidate(
            image_url='https://nac.cuhk.edu.hk/photos/room1.jpg',
            source_url='https://nac.cuhk.edu.hk/hostels/chih-hsing',
            title='新亚书院知行楼双人间室内环境',
            caption='知行楼宿生双人房间书桌与床铺内景',
            visual_category='interior',
            provider_rank=4,
        )
        common = img_candidate(
            image_url='https://nac.cuhk.edu.hk/photos/lounge1.jpg',
            source_url='https://nac.cuhk.edu.hk/hostels/chih-hsing',
            title='新亚书院知行楼公共空间交谊厅',
            caption='知行楼公共交谊厅与茶水间',
            visual_category='common_area',
            provider_rank=5,
        )

        ranked = rank_images(
            '新亚书院知行楼宿舍',
            [ext_1, ext_2, ext_repost, interior, common],
            host_ctx=host(),
        )
        # No hard domain cap: all 4 nac.cuhk.edu.hk photos survive alongside the repost
        nac_urls = [r['image_url'] for r in ranked if 'nac.cuhk.edu.hk' in r['image_url']]
        self.assertEqual(len(nac_urls), 4)
        # Top 3 cover all 3 distinct visual categories (exterior, interior, common_area)!
        top3_categories = {r['visual_category'] for r in ranked[:3]}
        self.assertEqual(top3_categories, {'exterior', 'interior', 'common_area'})
        # Syndicated repost does not beat novel categories from the primary producer
        self.assertIn(ext_repost['image_url'], [r['image_url'] for r in ranked[3:]])

    def test_multi_entity_comparison_covers_both_dorms_and_suppresses_wrong_college(self):
        chih_1 = img_candidate(
            image_url='https://nac.cuhk.edu.hk/chih1.jpg',
            title='新亚书院知行楼外观',
            caption='新亚书院知行楼宿舍外景',
            visual_category='exterior',
            provider_rank=1,
        )
        chih_2 = img_candidate(
            image_url='https://nac.cuhk.edu.hk/chih2.jpg',
            title='新亚书院知行楼外观侧拍',
            caption='新亚书院知行楼外景图',
            visual_category='exterior',
            provider_rank=2,
        )
        xuesi_1 = img_candidate(
            image_url='https://nac.cuhk.edu.hk/xuesi1.jpg',
            title='新亚书院学思楼外观',
            caption='新亚书院学思楼宿舍外景',
            visual_category='exterior',
            provider_rank=3,
        )
        wrong_college_8k = img_candidate(
            image_url='https://shaw.cuhk.edu.hk/kuomou-8k.jpg',
            source_url='https://shaw.cuhk.edu.hk/hostels',
            title='逸夫书院国楙楼宿舍外观',
            caption='香港中文大学逸夫书院学生宿舍高清全景',
            visual_category='exterior',
            width=7680,
            height=4320,
            provider_rank=1,
        )

        ranked = rank_images(
            '新亚书院知行楼与学思楼宿舍比较',
            [wrong_college_8k, chih_1, chih_2, xuesi_1],
            host_ctx=host(),
        )
        top2_urls = {r['image_url'] for r in ranked[:2]}
        self.assertEqual(top2_urls, {'https://nac.cuhk.edu.hk/chih1.jpg', 'https://nac.cuhk.edu.hk/xuesi1.jpg'})
        self.assertEqual(ranked[-1]['image_url'], 'https://shaw.cuhk.edu.hk/kuomou-8k.jpg')
        self.assertLess(ranked[-1]['score'], 0)

    def test_resolution_never_overrides_wrong_entity_or_wrong_model_variant(self):
        # 8K rank-1 wrong generation ('iPhone 15 Pro') and wrong tier ('iPhone 16 Pro Max')
        # vs modest 480x360 rank-9 exact match ('iPhone 16 Pro')
        wrong_gen_8k = img_candidate(
            image_url='https://cdn.example.com/iphone15pro-8k.jpg',
            source_url='https://cdn.example.com/apple-phones',
            title='Apple iPhone 15 Pro Natural Titanium',
            caption='Official 8K studio photo of iPhone 15 Pro',
            alt='iPhone 15 Pro',
            entity_hint='iPhone 15 Pro',
            visual_category='product',
            width=7680,
            height=4320,
            provider_rank=1,
            query='iPhone 16 Pro',
        )
        # Comparison figure where shared caption mentions iPhone 16 Pro, but alt/entity_hint is iPhone 15 Pro!
        comparison_wrong_fig = img_candidate(
            image_url='https://review.example.com/fig1-15pro.jpg',
            source_url='https://review.example.com/16pro-vs-15pro',
            title='iPhone 15 Pro bezel',
            caption='Left: iPhone 15 Pro compared side-by-side with iPhone 16 Pro',
            alt='iPhone 15 Pro',
            entity_hint='iPhone 15 Pro',
            visual_category='product',
            width=3840,
            height=2160,
            provider_rank=1,
            query='iPhone 16 Pro',
        )
        wrong_tier_4k = img_candidate(
            image_url='https://cdn.example.com/iphone16promax-4k.jpg',
            source_url='https://cdn.example.com/apple-phones',
            title='Apple iPhone 16 Pro Max 6.9-inch',
            caption='4K render of iPhone 16 Pro Max',
            alt='iPhone 16 Pro Max',
            entity_hint='iPhone 16 Pro Max',
            visual_category='product',
            width=3840,
            height=2160,
            provider_rank=1,
            query='iPhone 16 Pro',
        )
        exact_modest = img_candidate(
            image_url='https://cdn.example.com/iphone16pro-480p.jpg',
            source_url='https://cdn.example.com/iphone-16-pro',
            title='Apple iPhone 16 Pro Desert Titanium',
            caption='Hands-on photo of iPhone 16 Pro 6.3-inch',
            alt='iPhone 16 Pro',
            entity_hint='iPhone 16 Pro',
            visual_category='product',
            width=480,
            height=360,
            provider_rank=9,
            query='iPhone 16 Pro',
        )

        ranked = rank_images(
            'iPhone 16 Pro',
            [wrong_gen_8k, comparison_wrong_fig, wrong_tier_4k, exact_modest],
            host_ctx=host(),
        )
        self.assertEqual(ranked[0]['image_url'], 'https://cdn.example.com/iphone16pro-480p.jpg')
        for wrong in ranked[1:]:
            self.assertEqual(wrong['components']['mismatch_penalty'], 1.0)
            self.assertEqual(wrong['components']['quality'], 0.0)
            self.assertGreater(ranked[0]['score'], wrong['score'] + 0.4)

        # CJK + alphanumeric supply-chain / consumer electronics model disambiguation: 小米14 Ultra vs 小米13 Ultra, RTX 4090D vs RTX 4090
        rtx_exact = img_candidate(
            image_url='https://gpu.example.com/4090d.jpg',
            title='NVIDIA GeForce RTX 4090D 显卡实拍',
            caption='RTX 4090D 包装与散热器外观',
            alt='RTX 4090D',
            width=600,
            height=400,
            provider_rank=5,
        )
        rtx_wrong = img_candidate(
            image_url='https://gpu.example.com/4090-fe-8k.jpg',
            title='NVIDIA GeForce RTX 4090 Founders Edition',
            caption='RTX 4090 8K official press render',
            alt='RTX 4090',
            width=7680,
            height=4320,
            provider_rank=1,
        )
        gpu_ranked = rank_images('RTX 4090D 外观', [rtx_wrong, rtx_exact], host_ctx=host())
        self.assertEqual(gpu_ranked[0]['image_url'], 'https://gpu.example.com/4090d.jpg')
        self.assertTrue(gpu_ranked[1]['explanation']['mismatch_reasons'])

    def test_explainable_score_decomposition_and_monotonic_order(self):
        candidates = [
            img_candidate(image_url=f'https://nac.cuhk.edu.hk/img{i}.jpg', provider_rank=i,
                          visual_category=('exterior' if i % 2 else 'interior'))
            for i in range(1, 6)
        ]
        ranked = rank_images('新亚书院知行楼', candidates, host_ctx=host())
        scores = [r['score'] for r in ranked]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for item in ranked:
            self.assertAlmostEqual(item['score'], sum(item['contributions'].values()), places=9)


if __name__ == '__main__':
    unittest.main()
