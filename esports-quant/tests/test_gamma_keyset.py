import gzip,io,json,unittest,urllib.error,urllib.parse
from unittest.mock import patch
from esports_quant.feed import _event_page,discover,parse_events,discovery_tags,reconcile_resolutions

def response(data):
    return io.BytesIO(json.dumps(data).encode())

def event():
    return {'id':'1','title':'CS2: A vs B','live':True,'markets':[{'question':'Map 1 Winner','conditionId':'x','clobTokenIds':'["a","b"]','outcomes':'["A","B"]','feesEnabled':False}]}

class Keyset(unittest.TestCase):
    def test_header_and_response(self):
        with patch('urllib.request.urlopen',return_value=response({'events':[event()],'next_cursor':'a+b/='})) as u:
            events,cursor=_event_page({'limit':1})
            req=u.call_args.args[0]
            self.assertEqual(req.get_header('Accept'),'application/json')
            self.assertEqual(req.get_header('Accept-encoding'),'gzip')
            self.assertIn('/events/keyset?',req.full_url)
            self.assertEqual(cursor,'a+b/='); self.assertEqual(events,[event()])
    def test_cursor_walk_and_live_filter(self):
        requests=[]
        def fake(req,timeout):
            params=urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query); requests.append(params)
            self.assertNotIn('offset',params); self.assertEqual(params['live'],['true'])
            return response({'events':[event()],'next_cursor':'a+b/='} if 'after_cursor' not in params else {'events':[]})
        with patch('urllib.request.urlopen',side_effect=fake): result=discover()
        self.assertEqual(len(result),2); self.assertEqual(len(requests),2*len(discovery_tags(None)))
        self.assertEqual(requests[1]['after_cursor'],['a+b/='])
    def test_repeated_cursor_rejects_incomplete_catalogue(self):
        with patch('esports_quant.feed._event_page',side_effect=lambda p:([event()],'same')) as u:
            with self.assertLogs('esports_quant.feed',level='WARNING'):
                with self.assertRaisesRegex(RuntimeError,'incomplete'): discover(pages=99)
        self.assertEqual(u.call_count,2*len(discovery_tags(None)))
    def test_invalid_page_and_http_error(self):
        with patch('urllib.request.urlopen',return_value=response([])):
            with self.assertRaises(ValueError): _event_page({})
        with patch('urllib.request.urlopen',side_effect=urllib.error.HTTPError('https://example.com',406,'Not Acceptable',{},io.BytesIO(b'diagnostic'))):
            with self.assertRaisesRegex(RuntimeError,'406.*diagnostic'): _event_page({})
    def test_empty_vs_failed(self):
        with patch('esports_quant.feed._event_page',return_value=([],None)) as p:
            self.assertEqual(discover(True),[]); self.assertNotIn('live',p.call_args.args[0])
        with patch('esports_quant.feed._event_page',side_effect=RuntimeError('406')):
            with self.assertLogs('esports_quant.feed',level='WARNING'):
                with self.assertRaisesRegex(RuntimeError,'Discovery failed'): discover()

    def test_partial_tag_failure_rejects_partial_catalogue(self):
        tags=discovery_tags(None)
        def fake(params):
            if params['tag_slug']==tags[1]:
                raise RuntimeError('temporary tag outage')
            return ([event()] if params['tag_slug']==tags[0] else [],None)
        with patch('esports_quant.feed._event_page',side_effect=fake):
            with self.assertLogs('esports_quant.feed',level='WARNING'):
                with self.assertRaisesRegex(RuntimeError,'refusing a partial catalogue'):
                    discover()

    def test_gamma_reconciles_only_unambiguous_closed_binary_markets(self):
        markets=[
            type('M',(),{'market':'resolved','asset':'a'})(),
            type('M',(),{'market':'resolved','asset':'b'})(),
            type('M',(),{'market':'open','asset':'c'})(),
            type('M',(),{'market':'open','asset':'d'})(),
            type('M',(),{'market':'void','asset':'e'})(),
            type('M',(),{'market':'void','asset':'f'})(),
        ]
        payload=[
            {'conditionId':'resolved','closed':True,'clobTokenIds':'["a","b"]','outcomePrices':'["1","0"]'},
            {'conditionId':'open','closed':False,'clobTokenIds':'["c","d"]','outcomePrices':'["0.7","0.3"]'},
            {'conditionId':'void','closed':True,'clobTokenIds':'["e","f"]','outcomePrices':'["0.5","0.5"]'},
        ]
        with patch('urllib.request.urlopen',return_value=response(payload)) as request:
            rows=reconcile_resolutions(markets)
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['market'],rows[0]['winner'],rows[0]['source']),('resolved','a','gamma_reconciliation'))
        query=urllib.parse.parse_qs(urllib.parse.urlsplit(request.call_args.args[0].full_url).query)
        self.assertEqual(query['closed'],['any'])
        self.assertEqual(set(query['condition_ids']),{'resolved','open','void'})

    def test_unrelated_esports_tag(self):
        self.assertEqual(parse_events([{'id':'2','title':'Will MoistCr1TiKaL get a haircut in 2026?','tags':[{'slug':'esports'}],'live':True,'markets':event()['markets']}]),[])

    def test_compressed_pages_required_by_server(self):
        def fake(req,timeout):
            params=urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)
            if int(params['limit'][0])>50 and req.get_header('Accept-encoding')!='gzip':
                raise urllib.error.HTTPError(req.full_url,406,'Not Acceptable',{},io.BytesIO(b'{"error":"gzip_required"}'))
            data={'events':[event()]}
            r=io.BytesIO(gzip.compress(json.dumps(data).encode())); r.headers={'Content-Encoding':'gzip'}; return r
        with patch('urllib.request.urlopen',side_effect=fake): self.assertEqual(len(discover()),2)
    def test_compressed_error(self):
        err=urllib.error.HTTPError('https://example.com',406,'Not Acceptable',{'Content-Encoding':'gzip'},io.BytesIO(gzip.compress(b'{"error":"gzip_required"}')))
        with patch('urllib.request.urlopen',side_effect=err):
            with self.assertRaisesRegex(RuntimeError,'406.*gzip_required'): _event_page({})
    def test_corrupt_gzip(self):
        r=io.BytesIO(b'not compressed'); r.headers={'Content-Encoding':'gzip'}
        with patch('urllib.request.urlopen',return_value=r):
            with self.assertRaisesRegex(ValueError,'invalid gzip'): _event_page({})
    def test_gzip_without_header(self):
        r=io.BytesIO(gzip.compress(json.dumps({'events':[event()]}).encode()))
        with patch('urllib.request.urlopen',return_value=r): self.assertEqual(_event_page({}),([event()],None))
