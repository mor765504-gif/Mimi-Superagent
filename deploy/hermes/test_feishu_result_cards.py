"""Semantic/layout tests. A layout fixture is deliberately not a Lark wire card."""
import copy
import importlib
import json
import unittest


def payload(n=3, statuses=None, buttons=False):
    rows=[dict(id=str(i), title='正式名称 '+str(i), subtitle='编号 · L2', tile='SOC', status_class=(statuses or ['ok']*n)[i], status_text='已确认', source_url='https://example.org/source?private=1') for i in range(n)]
    return dict(conclusion='已经查齐了', groups=[dict(id='g', title='上学期', rows=rows)], question='接着查吗？' if buttons else None, buttons=[dict(id='continue',label='接着查',kind='primary'),dict(id='stop',label='先这样',kind='secondary')] if buttons else [])


class ResultTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('feishu_result_cards'), 'U1 result module missing')
        self.ui=importlib.import_module('feishu_result_cards')

    def test_folded_result_uses_default_transparent_panel_and_keeps_hidden_rows(self):
        # One seven-row group actually folds; the 5/4/2 live sample has no panel.
        view=self.ui.validate_result(payload(7,['ok']*7))
        card=self.ui.render_result(view)
        def walk(value):
            if isinstance(value,dict):
                yield value
                for child in value.values():yield from walk(child)
            elif isinstance(value,list):
                for child in value:yield from walk(child)
        panels=[node for node in walk(card) if node.get('tag')=='collapsible_panel']
        self.assertEqual(len(panels),1)
        self.assertNotIn('background_color',panels[0])
        self.assertFalse(panels[0]['expanded'])
        hidden=json.dumps(panels[0]['elements'],ensure_ascii=False)
        for row in view.groups[0].rows[5:]:self.assertIn(row.title,hidden)
        self.assertLessEqual(self.ui.card_metrics(card)['components'],200)

    def test_horizontal_rows_do_not_give_text_the_full_card_width(self):
        # Official interactive_container.fill is maximum card width, not flex:1.
        # This caused tile / text / status to wrap into separate desktop rows.
        card=self.ui.render_result(self.ui.validate_result(payload()))
        group=next(x for x in card['body']['elements'] if x.get('corner_radius')=='12px')
        rows=[x for x in group['elements'] if x.get('direction')=='horizontal']
        self.assertEqual(len(rows),3)
        for row in rows:
            tile,text,status,arrow=row['elements']
            self.assertEqual(tile['width'],'28px')
            self.assertEqual(text['width'],'auto')
            self.assertEqual(status['width'],'auto')
            self.assertEqual(arrow['width'],'auto')
            self.assertEqual(row['horizontal_spacing'],'10px')
            self.assertEqual(row['hover_tips']['content'],'打开来源')
            self.assertEqual(row['behaviors'][0]['type'],'open_url')
            self.assertTrue(all(x['text']['lines']==1 for x in text['elements']))

    def test_card_threshold_and_button_exception(self):
        self.assertFalse(self.ui.should_present(self.ui.validate_result(payload(2))))
        self.assertTrue(self.ui.should_present(self.ui.validate_result(payload(2,buttons=True))))
        self.assertTrue(self.ui.should_present(self.ui.validate_result(payload(3))))

    def test_six_visible_seven_normal_five_visible_seven_attention_all_visible(self):
        for n, states, expected in [(6,['ok']*6,6),(7,['ok']*7,5),(7,['todo']*7,7),(7,['ok']*4+['bad','maybe','todo'],5)]:
            rows=self.ui.validate_result(payload(n,states)).groups[0].rows
            visible, hidden=self.ui.split_visible_rows(rows)
            self.assertEqual(len(visible),expected)
            self.assertEqual(len(visible)+len(hidden), n)
            self.assertEqual(set(r.id for r in visible)&set(r.id for r in hidden),set())
            self.assertFalse(any(r.status_class in ('bad','maybe','todo') for r in hidden))
        self.assertEqual([r.id for r in visible[:3]],['4','5','6'])

    def test_statistics_use_all_rows_and_info_omits_optional_statistics(self):
        p=payload(7,['ok']*5+['maybe','todo'])
        layout=self.ui.build_layout(self.ui.validate_result(p))
        self.assertEqual(layout['statistics'],[{'count':5,'status_class':'ok'},{'count':1,'status_class':'maybe'},{'count':1,'status_class':'todo'}])
        p['groups'][0]['rows'][0]['status_class']='info'
        self.assertEqual(self.ui.build_layout(self.ui.validate_result(p))['statistics'],[])

    def test_titles_not_truncated_and_links_not_invented(self):
        p=payload(); p['groups'][0]['rows'][0]['title']='A'*180
        del p['groups'][0]['rows'][1]['source_url']
        layout=self.ui.build_layout(self.ui.validate_result(p))
        row=layout['groups'][0]['visible'][0]
        self.assertEqual(row['title'],'A'*180)
        self.assertEqual(row['title_lines'],1)
        self.assertEqual(row['source_label'],'example.org/source')
        self.assertEqual(row['source_url'],'https://example.org/source?private=1')
        self.assertEqual(row['source_icon'],'right_outlined')
        self.assertIsNone(layout['groups'][0]['visible'][1]['source_icon'])

    def test_three_buttons_vertical_and_consumed_choice(self):
        p=payload(buttons=True)
        p['buttons'].append(dict(id='cancel',label='取消',kind='danger'))
        view=self.ui.validate_result(p)
        layout=self.ui.build_layout(view,dict(state='selected',chosen_button_id='continue',selected_at='18:42'))
        self.assertEqual(layout['button_layout'],'vertical')
        self.assertEqual(layout['choice_note'],'已选择 · 18:42')
        self.assertTrue(all(not b['enabled'] for b in layout['buttons']))
        self.assertEqual(layout['buttons'][0]['icon'],'done_outlined')
        text=self.ui.build_layout(view,dict(state='text_replied'))
        self.assertEqual(text['choice_note'],'已在对话中回复')
        self.assertEqual(self.ui.build_layout(self.ui.validate_result(payload(buttons=True)))['button_layout'],'horizontal')

    def test_31_rows_requires_existing_document_and_30_preserves_details(self):
        self.assertEqual(self.ui.build_layout(self.ui.validate_result(payload(30)))['row_count'],30)
        with self.assertRaises(self.ui.DetailDocumentRequired):
            self.ui.build_layout(self.ui.validate_result(payload(31)))
        p=payload(31);p['detail_document_url']='https://example.org/document'
        layout=self.ui.build_layout(self.ui.validate_result(p))
        self.assertEqual(layout['groups'],[])
        self.assertEqual(layout['detail_document_url'],'https://example.org/document')

    def test_semantic_validation_cannot_accept_arbitrary_json_or_mixed_tiles(self):
        for change in ('unknown','status','duplicate','url','tiles','buttons','label'):
            p=payload(buttons=True)
            if change=='unknown':p['card']={'schema':'2.0'}
            if change=='status':p['groups'][0]['rows'][0]['status_class']='invented'
            if change=='duplicate':p['groups'][0]['rows'][1]['id']='0'
            if change=='url':p['groups'][0]['rows'][0]['source_url']='javascript:x'
            if change=='tiles':del p['groups'][0]['rows'][0]['tile']
            if change=='buttons':p['buttons'][1]['kind']='primary'
            if change=='label':p['buttons'][0]['label']='/restart'
            with self.subTest(change=change),self.assertRaises(ValueError): self.ui.validate_result(p)

    def test_bound_buttons_only_carry_identifiers_and_official_disabled_fields(self):
        self.assertTrue(hasattr(self.ui,'render_result'),'wire renderer missing')
        view=self.ui.validate_result(payload(buttons=True))
        card=self.ui.render_result(view, capabilities={'card_id':'card123','revision':1})
        def walk(x):
            if isinstance(x,dict):
                yield x
                for v in x.values():yield from walk(v)
            elif isinstance(x,list):
                for v in x:yield from walk(v)
        values=[b['value'] for x in walk(card) for b in x.get('behaviors',[]) if b['type']=='callback']
        self.assertEqual(values,[{'namespace':'assisthub.ui.v1','card_id':'card123','revision':1,'button_id':'continue'}, {'namespace':'assisthub.ui.v1','card_id':'card123','revision':1,'button_id':'stop'}])
        self.assertTrue(all('label' not in v for v in values))
        chosen=self.ui.render_result(view,{'state':'text_replied'}, {'card_id':'card123','revision':1})
        disabled=[x for x in walk(chosen) if x.get('disabled') is True]
        self.assertEqual(len(disabled),2)
        self.assertEqual(disabled[0]['disabled_tips'],{'tag':'plain_text','content':'已经选过了'})
        self.assertTrue(any(x.get('lines')==1 for x in walk(card)))
        self.assertFalse(any('max_lines' in x or 'font_weight' in x or 'bold' in x for x in walk(card)))

    def test_disabled_buttons_use_neutral_background_preserving_selected_colors(self):
        view=self.ui.validate_result(payload(buttons=True))
        def buttons(node):
            if isinstance(node,dict):
                if any(b.get('type')=='callback' for b in node.get('behaviors',[])):yield node
                for value in node.values():yield from buttons(value)
            elif isinstance(node,list):
                for value in node:yield from buttons(value)
        for chosen in (None,'continue','stop'):
            choice={'state':'selected','chosen_button_id':chosen,'selected_at':'18:42'} if chosen else {'state':'text_replied'}
            with self.subTest(chosen=chosen):
                card=self.ui.render_result(view,choice,{'card_id':'card123','revision':1})
                for node in buttons(card):
                    bid=node['behaviors'][0]['value']['button_id'];label=node['elements'][0]
                    self.assertTrue(node['disabled'])
                    if bid==chosen:
                        self.assertEqual(node['background_style'],'cus-btn' if bid=='continue' else 'cus-group')
                        self.assertEqual(label['text']['text_color'],'cus-btn-text' if bid=='continue' else 'default')
                        self.assertEqual(label['icon']['token'],'done_outlined')
                    else:
                        self.assertEqual(node['background_style'],'cus-group')
                        self.assertEqual(label['text']['text_color'],'cus-text-3')
                        self.assertNotIn('icon',label)

    def test_component_budget_standard_11_and_complex_30(self):
        self.assertTrue(hasattr(self.ui,'render_result'),'wire renderer missing')
        p=payload(11, ['ok']*8+['maybe','todo','todo'],buttons=True)
        rows=p['groups'][0]['rows'];p['groups']=[dict(id='g',title='上学期',rows=rows[:5]),dict(id='g2',title='下学期',rows=rows[5:9]),dict(id='g3',title='待查',rows=rows[9:])]
        card=self.ui.render_result(self.ui.validate_result(p),capabilities={'card_id':'sample','revision':1})
        def count(x):
            if isinstance(x,dict):return int('tag' in x)+sum(count(v) for v in x.values())
            if isinstance(x,list):return sum(count(v) for v in x)
            return 0
        self.assertLessEqual(count(card),200)
        self.assertLessEqual(self.ui.card_metrics(card)['container_depth'],5)
        with self.assertRaises(self.ui.CardLimitExceeded):self.ui.render_result(self.ui.validate_result(payload(30)))
        p=payload(30);p['detail_document_url']='https://example.org/details'
        short=self.ui.render_result(self.ui.validate_result(p))
        self.assertLessEqual(count(short),200)
        self.assertIn('明细太长',json.dumps(short,ensure_ascii=False))

    def test_wire_card_uses_official_v2_fields(self):
        view=self.ui.validate_result(payload())
        self.assertTrue(hasattr(self.ui,'render_result'),'wire renderer missing')
        card=self.ui.render_result(view)
        self.assertEqual(card['schema'],'2.0')
        self.assertEqual(card['config']['width_mode'],'default')
        self.assertNotIn('header',card)
        self.assertIsInstance(card['config']['summary'],dict)
        self.assertEqual(card['config']['style']['color']['cus-btn']['dark_mode'],'#F2F2F7')
        self.assertIn('interactive_container',json.dumps(card))
        self.assertNotIn('css',json.dumps(card))
        layout=self.ui.build_layout(view)
        self.assertEqual(layout['format'],'assisthub.ui.layout.v1')
        self.assertNotIn('schema',layout)
        self.assertNotIn('header',layout)
        self.assertNotIn('css',json.dumps(layout))
        self.assertEqual(view.groups[0].rows[0].title,'正式名称 0')

if __name__ == '__main__':unittest.main()
