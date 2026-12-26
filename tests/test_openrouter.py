"""Provider isolation, onboarding, and real SDK wire compatibility without network."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace as NS
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

import httpx
import httpx2
from openai import OpenAI
from flask import Flask
from werkzeug.test import Client
from werkzeug.wrappers import Response
from ankiagent import llm, llm_client
from ankiagent.desktop import DesktopManager, create_desktop_app, validate_key
from ankiagent.settings import SettingsStore


class OpenRouterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.collection = self.root / 'collection.anki2'
        with sqlite3.connect(self.collection) as db:
            db.executescript("CREATE TABLE decks (id INTEGER, name TEXT); INSERT INTO decks VALUES(1,'Study');")
        env = patch.dict(os.environ, {'LLM_PROVIDER':'groq', 'LLM_MODEL':'',
            'GROQ_API_KEY':'', 'OPENROUTER_API_KEY':'', 'DECK_PATH':'', 'ANKIAGENT_DATA_DIR':str(self.root)})
        env.start(); self.addCleanup(env.stop)
        llm_client.reset_clients(); self.addCleanup(llm_client.reset_clients)
        self.store = SettingsStore(self.root / 'preferences')
        self.store.save({'deck_path':str(self.collection), 'deck_name':'Study'}, 'sk-or-saved')
        backend = Flask('fixture'); backend.add_url_rule('/', view_func=lambda: 'Ready')
        self.manager = DesktopManager(self.store, Mock(return_value=backend))
        self.validator = Mock()
        app, _ = create_desktop_app(self.manager, key_validator=self.validator)
        self.client = Client(app, Response)

    def post(self, route, data):
        return self.client.post('/api/setup/' + route, json=data, base_url='http://127.0.0.1',
            headers={'X-AnkiAgent-Setup-Token':self.manager.token})

    def test_only_openrouter_is_saved_and_old_key_is_never_reused(self):
        self.store.vault.path.write_text("GROQ_API_KEY=gsk_saved\n")
        legacy = {**self.store.read(), 'provider':'groq'}
        self.store.path.write_text(json.dumps(legacy))
        self.manager = DesktopManager(self.store, self.manager.backend_factory)
        app, _ = create_desktop_app(self.manager, key_validator=self.validator)
        self.client = Client(app, Response)
        self.manager._prepare()
        self.assertEqual(self.manager.status, 'setup')
        self.assertIn("OpenRouter", self.manager.message)
        self.assertEqual(self.manager.config["deck_name"], "Study")
        with patch.object(self.manager, 'prepare'):
            r = self.post('save', {'path':str(self.collection), 'deck':'Study',
                                   'keys': {'openrouter':'sk-or-new'}})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.post('save', {'path':str(self.collection),
                'keys':{'openrouter':''}}).status_code, 200)
        self.validator.assert_called_once_with('sk-or-new', 'openrouter')
        self.assertEqual(self.store.get_key(), 'sk-or-new')
        self.assertEqual(self.store.vault.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('sk-or-new', self.store.path.read_text())
        self.assertIn('GROQ_API_KEY=gsk_saved', self.store.vault.path.read_text())
        self.manager._prepare()
        self.assertEqual(self.manager.status, 'ready')
        self.assertEqual(llm_client.available_models(), llm_client.OPENROUTER_MODELS)
        with self.assertRaises(ValueError):
            llm_client.get_model("openai/gpt-oss-120b")

    def test_openrouter_launch_survives_deprecated_provider_in_settings(self):
        self.store.path.write_text(json.dumps({**self.store.read(), "provider":"groq"}))
        manager = DesktopManager(self.store, self.manager.backend_factory)
        manager._prepare()
        self.assertEqual(manager.status, "ready")
        self.assertEqual(os.environ["OPENROUTER_API_KEY"], "sk-or-saved")
        self.assertEqual(os.environ["LLM_PROVIDER"], "openrouter")
        self.assertEqual(set(llm_client.model_groups()), {"OpenRouter"})

    def test_no_key_or_invalid_key_cannot_partially_save_other_keys(self):
        self.store.vault.path.unlink()
        with patch.object(self.manager, 'prepare') as prepare:
            r = self.post('save', {'path':str(self.collection), 'keys':{}})
            self.assertEqual(r.status_code, 400)
            def validate(key, provider):
                if provider == 'openrouter': raise ValueError('Rejected')
            self.validator.side_effect = validate
            r = self.post('save', {'path':str(self.collection), 'keys':{'groq':'gsk_new','openrouter':'bad'}})
            self.assertEqual(r.status_code, 400)
            self.assertFalse(self.store.vault.path.exists())
            r = self.post('save', {'path':str(self.collection), 'keys':{'unknown':'key'}})
            self.assertEqual(r.status_code, 400)
            prepare.assert_not_called()

    def test_concurrent_requests_use_openrouter_without_changing_the_model(self):
        barrier = Barrier(2)
        router = Mock()
        sent = {}
        def complete(**kwargs):
            sent[kwargs['model']] = kwargs
            barrier.wait(timeout=5)
            return NS(choices=[NS(message=NS(content='{"keep":[]}'))])
        router.chat.completions.create.side_effect = complete
        with patch.object(llm_client, '_OPENROUTER_CLIENT', router):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(llm._screen_batch, 'heart', [], [(0,{'front':'Heart'})], model=m)
                           for m in ('deepseek/deepseek-v4.1-flash-1214','openai/gpt-6-luna')]
                for future in futures:
                    self.assertIsNone(future.result()[1])
        self.assertEqual(len(sent), 2)
        for options in sent.values():
            self.assertIn('max_tokens', options)
            self.assertNotIn('include_reasoning', options)
            self.assertEqual(options['extra_body']['reasoning']['effort'], 'low')
        self.assertNotIn('temperature', sent['openai/gpt-6-luna'])

    def test_search_planner_preserves_provider_signatures_for_tool_results(self):
        signature = [{'index':0,'type':'reasoning.encrypted','data':'opaque-signature'}]
        calls = []
        def handler(request):
            calls.append(json.loads(request.content))
            message = {'role':'assistant','content':'{"keywords":"heart"}'}
            if len(calls) == 1:
                message.update(content='', reasoning_details=signature, tool_calls=[{
                    'id':'tag1','type':'function','function':{'name':'find_tags','arguments':'{"substring":"heart"}'},
                    'extra_content':{'google':{'thought_signature':'tool-signature'}}}])
            return httpx2.Response(200,json={'id':'test','object':'chat.completion','created':0,
                'model':'deepseek/deepseek-v4.1-flash-1214','choices':[{'index':0,'finish_reason':'tool_calls' if len(calls)==1 else 'stop','message':message}]})
        with patch.dict(os.environ, {'ANKIAGENT_PROVIDERS':'groq,openrouter'}):
            with OpenAI(api_key='sk-or-fixture',base_url=llm_client.OPENROUTER_BASE_URL,
                http_client=httpx2.Client(transport=httpx2.MockTransport(handler))) as client:
                with patch.object(llm_client,'_OPENROUTER_CLIENT',client), patch.object(llm.search,'find_tags',return_value=[]):
                    plan = llm._run_planner('Find cards','heart',{'thinking':[]},model='deepseek/deepseek-v4.1-flash-1214')
        self.assertEqual(plan, {'keywords':'heart'})
        assistant = next(m for m in calls[1]['messages'] if m['role']=='assistant')
        self.assertEqual(assistant['reasoning_details'], signature)
        self.assertEqual(assistant['tool_calls'][0]['extra_content']['google']['thought_signature'], 'tool-signature')

    def test_initial_environment_keys_are_persisted_before_first_settings_save(self):
        self.store.path.unlink()
        self.store.vault.path.unlink()
        with patch.dict(os.environ, {'GROQ_API_KEY':'gsk_initial','OPENROUTER_API_KEY':'sk-or-initial'}):
            with patch.object(self.manager, 'prepare'):
                r = self.post('save', {'path':str(self.collection),'keys':{}})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('GROQ_API_KEY', self.store.vault.path.read_text())
        self.assertEqual(self.store.get_key('openrouter'), 'sk-or-initial')

    def test_key_status_never_returns_secrets(self):
        self.store.vault.set('sk-or-secret', 'openrouter')
        r = self.client.get('/api/setup/state', base_url='http://127.0.0.1',
            headers={'X-AnkiAgent-Setup-Token':self.manager.token})
        self.assertEqual(r.get_json()['saved_keys'], {'openrouter':True})
        self.assertNotIn(b'sk-or-secret', r.data)
        self.assertNotIn(b'gsk_saved', r.data)

    def test_key_validation_uses_authenticated_endpoint_and_redacts_errors(self):
        fake = Mock(); fake.__enter__ = Mock(return_value=fake); fake.__exit__ = Mock(return_value=False)
        fake.get.return_value.json.return_value = {'data':{'limit':5}}
        with patch('httpx.Client', return_value=fake):
            validate_key('sk-or-fixture', 'openrouter')
        self.assertEqual(fake.get.call_args.args, ('https://openrouter.ai/api/v1/key',))
        self.assertEqual(fake.get.call_args.kwargs['headers']['Authorization'], 'Bearer sk-or-fixture')
        response = httpx.Response(401, request=httpx.Request('GET','https://openrouter.ai/api/v1/key'))
        fake.get.return_value.raise_for_status.side_effect = httpx.HTTPStatusError('sk-or-secret', request=response.request, response=response)
        with patch('httpx.Client', return_value=fake), self.assertRaisesRegex(ValueError, 'OpenRouter did not accept') as err:
            validate_key('sk-or-fixture', 'openrouter')
        self.assertNotIn('sk-or-secret', str(err.exception))
        with self.assertRaisesRegex(ValueError, 'OpenRouter API key'):
            validate_key('gsk_wrong_provider', 'openrouter')

    def test_real_sdk_uses_openrouter_key_url_and_supported_options(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx2.Response(200, json={'id':'test','object':'chat.completion','created':0,
                'model':'openai/gpt-6-luna','choices':[{'index':0,'finish_reason':'stop',
                'message':{'role':'assistant','content':'Answer'}}]})
        with patch.dict(os.environ, {'LLM_PROVIDER':'openrouter','OPENROUTER_API_KEY':'sk-or-fixture','GROQ_API_KEY':'gsk_other'}):
            real_client = OpenAI(api_key='sk-or-fixture', base_url=llm_client.OPENROUTER_BASE_URL,
                http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), max_retries=0)
            self.addCleanup(real_client.close)
            with patch('openai.OpenAI', return_value=real_client) as factory:
                client = llm_client.get_client()
            self.assertEqual(factory.call_args.kwargs['api_key'], 'sk-or-fixture')
            self.assertEqual(factory.call_args.kwargs['base_url'], llm_client.OPENROUTER_BASE_URL)
            llm._chat_completion(client, model='openai/gpt-6-luna', messages=[{'role':'user','content':'Hello'}],
                temperature=.2, max_completion_tokens=1500, **llm_client.reasoning_kwargs('openai/gpt-6-luna'))
        request = calls[0]; payload = json.loads(request.content)
        self.assertEqual(str(request.url), 'https://openrouter.ai/api/v1/chat/completions')
        self.assertEqual(request.headers['authorization'], 'Bearer sk-or-fixture')
        self.assertEqual(payload['max_tokens'], 1500)
        self.assertNotIn('temperature', payload)
        self.assertNotIn('max_completion_tokens', payload)
        self.assertEqual(payload['reasoning'], {'effort':'low'})

    def test_free_router_ambient_uses_router_for_every_round_and_counts_actual_tokens(self):
        calls, events = [], []
        def handler(request):
            calls.append(json.loads(request.content))
            first = len(calls) == 1
            if first:
                delta = {"tool_calls": [{"index": 0, "id": "lookup", "type": "function",
                         "function": {"name": "search_deck", "arguments": '{"query":"alternative"}'}}]}
            else:
                delta = {"content": "Answer [1].\n\n**Tell them apart**\n- One [1].\n- Alternative [2]."}
            chunks = [
                {"id":"test", "object":"chat.completion.chunk", "created":0,
                 "model": "example/first:free" if first else "example/second:free",
                 "choices":[{"index":0, "delta":delta, "finish_reason":"tool_calls" if first else "stop"}]},
                {"choices":[], "usage":{"prompt_tokens":150, "completion_tokens":40, "total_tokens":190}},
            ]
            body = "".join("data: "+json.dumps(c)+"\n\n" for c in chunks) + "data: [DONE]\n\n"
            return httpx2.Response(200, text=body, headers={"content-type":"text/event-stream"})

        with OpenAI(api_key="sk-or-fixture", base_url=llm_client.OPENROUTER_BASE_URL,
                    http_client=httpx2.Client(transport=httpx2.MockTransport(handler))) as client, \
                patch.object(llm, "get_client", return_value=client), \
                patch.object(llm.search, "related_notes", return_value=[]), \
                patch.object(llm.search, "fast_search", return_value=[{"guid":"two","front":"Alternative"}]):
            answer, sources, debug = llm.tutor_chat([{"role":"user", "content":"One"}],
                review_note={"guid":"one","front":"One"}, model="openrouter/free", effort="auto", on_event=events.append)
        self.assertIn("Tell them apart", answer)
        self.assertEqual([s["guid"] for s in sources if s["cited"]], ["one","two"])
        self.assertEqual(calls[0]["tool_choice"]["function"]["name"], "search_deck")
        self.assertEqual(len(calls), 2)
        for payload in calls:
            self.assertEqual(payload["model"], "openrouter/free")
            self.assertNotIn("reasoning", payload)
            self.assertNotIn("temperature", payload)
            self.assertTrue(payload["stream"])
        self.assertEqual(debug["usage"], dict(input_tokens=300, output_tokens=80, cost_usd=0,
                                               estimated=False, unpriced=False))

    def test_streamed_provider_tool_signature_and_citations_survive_next_round(self):
        calls = []
        def handler(request):
            payload = json.loads(request.content); calls.append(payload)
            if len(calls) == 1:
                deltas = [
                    {'reasoning_details':[{'index':0,'type':'reasoning.encrypted','format':'google-gemini-v1','data':'opaque-'}]},
                    {'reasoning_details':[{'index':0,'type':'reasoning.encrypted','data':'signature'}],
                     'tool_calls':[{'index':0,'id':'search1','type':'function','function':{'name':'search_deck','arguments':'{"query":"heart"}'},'extra_content':{'google':{'thought_signature':'token'}}}]},
                ]; finish = 'tool_calls'
            else:
                deltas = [{'content':'Explanation [1].'}]; finish = 'stop'
            chunks = [{'id':'test','object':'chat.completion.chunk','created':0,'model':'deepseek/deepseek-v4.1-flash-1214',
                       'choices':[{'index':0,'delta':d,'finish_reason':None}]} for d in deltas]
            chunks.append({'choices':[{'index':0,'delta':{},'finish_reason':finish}]})
            chunks.append({'choices':[], 'usage':{'prompt_tokens':100 * len(calls), 'completion_tokens':23,
                'total_tokens':100 * len(calls) + 23, 'cost':.00017,
                'completion_tokens_details':{'reasoning_tokens':12}}})
            body = ''.join('data: '+json.dumps(c)+'\n\n' for c in chunks) + 'data: [DONE]\n\n'
            return httpx2.Response(200, text=body, headers={'content-type':'text/event-stream'})
        events = []
        with patch.dict(os.environ, {'LLM_PROVIDER':'openrouter'}):
            with OpenAI(api_key='sk-or-fixture', base_url=llm_client.OPENROUTER_BASE_URL,
                http_client=httpx2.Client(transport=httpx2.MockTransport(handler))) as client:
                with patch.object(llm, 'get_client', return_value=client), patch.object(llm.search, 'fast_search', return_value=[{'guid':'one','front':'Heart'}]):
                    answer, sources, debug = llm.tutor_chat([{'role':'user','content':'Explain heart'}], model='deepseek/deepseek-v4.1-flash-1214', on_event=events.append)
        self.assertEqual(answer, 'Explanation [1].')
        self.assertEqual(debug["usage"]["input_tokens"], 300)
        self.assertEqual(debug["usage"]["output_tokens"], 46)
        self.assertAlmostEqual(debug["usage"]["cost_usd"], .00034)
        self.assertFalse(debug["usage"]["estimated"])
        self.assertEqual([e["usage"] for e in events if e["event"] == "usage"][-1], debug["usage"])
        self.assertTrue(sources[0]['cited'])
        self.assertEqual(len(calls), 2)
        assistant = next(m for m in calls[1]['messages'] if m['role']=='assistant')
        self.assertEqual(assistant['reasoning_details'][0]['data'], 'opaque-signature')
        self.assertEqual(assistant['tool_calls'][0]['extra_content']['google']['thought_signature'], 'token')
        self.assertFalse(any('opaque' in str(e) for e in events))
        self.assertNotIn('temperature', calls[0])
        self.assertNotIn('error', debug)


if __name__ == '__main__':
    unittest.main()
