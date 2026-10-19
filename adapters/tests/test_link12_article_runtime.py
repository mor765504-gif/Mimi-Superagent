"""Host-only Node path and one absolute renderer budget."""
import os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from adapters.link_intake import x_content
from adapters.link_intake.tests.test_x_content import encoded,tweet,ID,ARTICLE

class ArticleRuntimeTests(unittest.TestCase):
    def parsed(self):
        article={'rest_id':ARTICLE,'title':'Title','content_state':{'blocks':[{'key':'a','type':'unstyled','text':'TAIL','data':{},'inlineStyleRanges':[],'entityRanges':[]}],'entityMap':[]},'media_entities':[]}
        return x_content.parse_original(encoded(tweet(article={'article_results':{'result':article}})),ID)
    def test_node_and_deadline_reach_both_render_entrypoints(self):
        for entry in ('markdown','offline'):
            deadline=time.monotonic()+2
            with patch.object(x_content,'render_article',return_value='<p>TAIL</p>') as renderer:
                if entry=='markdown':x_content.to_markdown(self.parsed(),deadline=deadline,node_binary='/trusted/node')
                else:x_content.render_offline(self.parsed(),{},deadline=deadline,node_binary='/trusted/node')
            self.assertEqual(renderer.call_args.kwargs,dict(deadline=deadline,node_binary='/trusted/node'))
    def test_configured_path_is_absolute_executable_and_never_from_article_data(self):
        from adapters.share_intake.article_runtime import configured_node
        self.assertIsNone(configured_node(None))
        for value in ('node','../node',True,'/missing-node'):
            with self.assertRaises(ValueError):configured_node(value)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'node';path.write_text('test')
            with self.assertRaises(ValueError):configured_node(str(path))
            path.chmod(0o700);self.assertEqual(configured_node(str(path)),str(path.resolve()))
    def test_remaining_budget_never_restarts_five_seconds_and_errors_are_bounded(self):
        article=self.parsed()['article']
        with patch.object(x_content.subprocess,'run') as run,patch('time.monotonic',return_value=1000):
            run.return_value.returncode=0;run.return_value.stdout=b'{"html":"<p>TAIL</p>","wasTruncated":false}'
            x_content.render_article(article,[],deadline=1000.25,node_binary='/trusted/node')
        self.assertEqual(run.call_args.kwargs['timeout'],.25)
        self.assertNotIn('shell',run.call_args.kwargs)
        with patch.object(x_content.subprocess,'run') as run,patch('time.monotonic',return_value=1000):
            with self.assertRaisesRegex(ValueError,'article_renderer_deadline'):
                x_content.render_article(article,[],deadline=999,node_binary='/trusted/node')
        run.assert_not_called()
