import asyncio, json, time, unittest, importlib.util
from unittest.mock import patch
from esports_quant.core import Market
from esports_quant.feed import stream

@unittest.skipUnless(importlib.util.find_spec('websockets'), 'websockets dependency not installed')
class WebsocketIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_real_local_socket_subscription_snapshot_delta_resolution(self):
        import websockets
        messages=[]; records=[]
        async def handler(ws):
            messages.append(json.loads(await ws.recv()))
            ts=str(int(time.time()*1000))
            await ws.send(json.dumps([{'event_type':'book','asset_id':'a','timestamp':ts,'bids':[{'price':'.49','size':'100'}],'asks':[{'price':'.51','size':'100'}]}]))
            await ws.send(json.dumps({'event_type':'price_change','timestamp':ts,'price_changes':[{'asset_id':'a','side':'BUY','price':'.49','size':'90'}]}))
            await ws.send(json.dumps({'event_type':'market_resolved','market':'m','winning_asset_id':'a','timestamp':ts}))
            await ws.wait_closed()
        async with websockets.serve(handler,'127.0.0.1',0) as server:
            port=server.sockets[0].getsockname()[1]
            with patch('esports_quant.feed.WS',f'ws://127.0.0.1:{port}'):
                await stream([Market('a','e','m','CS2','map','Test','A')],.3,records.append)
        self.assertEqual(messages[0]['assets_ids'],['a'])
        self.assertTrue(messages[0]['custom_feature_enabled'])
        self.assertEqual([x['type'] for x in records if x['type']!='feed_status'],['book','book','resolution','tick'])
        data_records=[x for x in records if x['type']!='feed_status']
        self.assertEqual(data_records[1]['bids'],[(.49,90)])


    async def test_silent_socket_is_reconnected_and_resubscribed(self):
        import websockets
        subscriptions=[]
        async def handler(ws):
            async for message in ws:
                if message.startswith('{'):
                    subscriptions.append(json.loads(message))
                # Deliberately ignore application PING and never send a frame.
        records=[]
        market=Market('a','e','m','CS2','map','Test','A')
        async with websockets.serve(handler,'127.0.0.1',0) as server:
            port=server.sockets[0].getsockname()[1]
            with patch('esports_quant.feed.WS',f'ws://127.0.0.1:{port}'):
                await stream([market],.35,records.append,heartbeat_interval=.02,idle_timeout=.07,
                             stable_after=1.,backoff_initial=.01,backoff_max=.02,backoff_jitter=0.)
        self.assertGreaterEqual(len(subscriptions),2)
        self.assertTrue(any(x.get('status')=='reconnecting' for x in records if x['type']=='feed_status'))
        self.assertTrue(any(x['type']=='gap' for x in records))
        final=[x for x in records if x['type']=='feed_status'][-1]
        self.assertFalse(final['connected'])
        self.assertGreaterEqual(final['reconnects'],1)
