"""SQLite restart, fencing, retained output and local identity boundaries."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
import uuid

from yt_downloader import app_paths, jobs
from yt_downloader.application import Application
from yt_downloader.contracts import AppError
from yt_downloader.job_store import JobStore
from yt_downloader.profile_store import DraftId

URL = 'https://youtu.be/YE7VzlLtp-4'
PRIVATE = 'SYNTHETIC_151_MUST_NOT_LOG'


class Recovery151(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.directory = base / 'application'
        self.directory.mkdir()
        self.home = base / 'profile'
        self.media = base / 'output'
        self.media.mkdir()
        self.marker = self.directory / '.installation-id'
        self.marker.write_text(str(uuid.uuid4()), 'ascii')
        for change in (patch.object(app_paths, 'APP_DIR', self.directory),
                       patch.object(app_paths, 'DEFAULT_CONFIG_PATH', base / 'absent')):
            change.start()
            self.addCleanup(change.stop)
        self.app = self.open_app()
        revision = self.app.profiles.execute('profiles', {})['revision']
        self.app.profiles.execute('create_profile', dict(revision=revision, name='editor'))
        self.args = dict(profile='editor', url=URL, output=str(self.media))
        self.execution = self.app.execution(self.args)

    def open_app(self):
        return Application(dict(home=self.home, channel='cli'))

    def create(self):
        payload = dict(self.execution, urls=[URL], indices=[0], context=self.app.context)
        return self.app.store.create('download', payload['scope'], self.args, payload, 'repeat-key')

    def test_expired_worker_generation_fences_late_writes_and_retry(self):
        store = self.app.store
        jid, token = self.create()
        store.claim(jid, token)
        with self.assertRaises(AppError):
            store.claim(jid, token)
        original = store.get(jid)
        self.assertEqual(self.create(), (jid, None))
        with patch('yt_downloader.job_store.time.time', return_value=time.time()+91):
            restarted = self.open_app()
            row = restarted.store.get(jid)
            self.assertGreater(row['generation'], original['generation'])
            self.assertIsNone(row['lease'])
            answer = json.loads(row['response'])
            self.assertEqual(answer['status'], 'failed')
            self.assertEqual(answer['items'][0]['input_index'], 0)
            for write in (store.heartbeat, store.check, store.claim):
                with self.assertRaises(AppError):
                    write(jid, token)
            with self.assertRaises(AppError):
                store.save(jid, token, json.loads(original['response']))
            with patch.object(jobs, 'launch') as launch:
                request = dict(profile='editor', job_id=jid, indices=[0], wait_seconds=0)
                retry = restarted.execute('retry', request)
                self.assertIsNone(retry['exit_code'], retry.get('error'))
                self.assertNotEqual(retry['job_id'], jid)
                launch.assert_called_once()
                child = json.loads(restarted.store.get(retry['job_id'])['payload'])
                self.assertEqual(child['indices'], [0])
                self.assertEqual(child['parent_id'], jid)
                self.assertEqual(child['options']['on_exists'], 'reuse')

    def test_cancel_retention_and_redaction(self):
        store = self.app.store
        jid, token = self.create()
        store.claim(jid, token)
        path = self.media / 'fixture.bin'
        path.write_bytes(b'local owner data')
        store.control(jid, cancel=True)
        now = time.time()
        with patch('yt_downloader.job_store.time.time', return_value=now+120):
            reopened = JobStore(self.app.state)
            self.assertEqual(reopened.get(jid)['status'], 'cancelled')
        query = dict(job_id=jid,profile='editor')
        self.assertTrue(reopened.entries(self.execution['scope'], 'job_log', query))
        with patch('yt_downloader.job_store.time.time', return_value=now+8*86400):
            reopened = JobStore(self.app.state)
            self.assertEqual(reopened.entries(self.execution['scope'], 'job_log', query), [])
            self.assertEqual(reopened.get(jid)['status'], 'cancelled')
        with patch('yt_downloader.job_store.time.time', return_value=now+32*86400):
            reopened = JobStore(self.app.state)
            with self.assertRaises(AppError):
                reopened.get(jid)
        self.assertEqual(path.read_bytes(), b'local owner data')
        self.assertNotIn(token.encode(), reopened.path.read_bytes())

    def test_500_item_snapshot_cursor_isolation_and_expiry(self):
        store = self.app.store
        args = dict(profile='editor', job_id='job_01JK2VZ9', limit=37)
        origin = dict(channel='mcp', roots=[str(self.media)], account_profiles={}, client_id='one')
        key = jobs._page_scope(origin, self.execution['scope'], 'job_status', args)
        data = dict(items=[dict(index=i,state='initial') for i in range(500)], total=500, status='running')
        first = store.page(data, 'items', args, key, mcp=True)
        cursor = first['page']['next_cursor']
        snapshot = first['page']['snapshot_id']
        data['items'][40]['state'] = 'updated'
        indices = [r['index'] for r in first['items']]
        while cursor:
            part = store.page(None, 'items', dict(args,cursor=cursor), key, mcp=True)
            self.assertEqual(part['page']['snapshot_id'],snapshot)
            self.assertEqual(part['total'],500)
            self.assertTrue(all(i['state']=='initial' for i in part['items']))
            indices.extend(i['index'] for i in part['items'])
            cursor = part['page']['next_cursor']
        self.assertEqual(indices,list(range(500)))
        follow = dict(args,cursor=first['page']['next_cursor'])
        foreign = jobs._page_scope(dict(origin, roots=[str(self.home)]), self.execution['scope'], 'job_status', args)
        other = jobs._page_scope(dict(origin, client_id='second'), self.execution['scope'], 'job_status', args)
        for scope in (foreign, other, 'other-job', 'different-profile'):
            with self.assertRaises(AppError) as err:
                store.page(None,'items',follow,scope)
            self.assertEqual(err.exception.code,'CONFLICT')
        with patch('yt_downloader.job_store.time.time', return_value=time.time()+920):
            reopened = JobStore(self.app.state)
            with self.assertRaises(AppError):
                reopened.page(None,'items',follow,key)

    def test_copy_and_recreate_never_inherit_jobs(self):
        jid, _ = self.create()
        current = self.app.profiles.execute('profile', dict(name='editor'))
        self.app.profiles.execute('save_profile', dict(name='editor', revision=current['revision'],
                                                       settings=dict(quality='720p')))
        self.assertEqual(self.create(),(jid,None))
        rev = self.app.profiles.execute('profiles', {})['revision']
        rev = self.app.profiles.execute('delete_profile', dict(name='editor',revision=rev))['revision']
        self.app.profiles.execute('create_profile',dict(name='editor',revision=rev))
        for op in ('job_status','job_log','retry','cancel'):
            response = self.app.execute(op,dict(profile='editor',job_id=jid))
            self.assertEqual(response['exit_code'],16,op)
            self.assertNotIn(str(self.media),json.dumps(response))
        self.assertEqual(self.app.execute('jobs', dict(profile='editor'))['data']['entries'],[])

    def test_missing_instance_draft_reads_guest_until_first_save(self):
        path = self.app.profiles.path
        doc = json.loads(path.read_bytes())
        for record in doc['profiles'].values():
            record.pop('profile_instance_id')
        path.write_text(json.dumps(doc),'utf8')
        before = path.read_bytes()
        first = self.app.execution(self.args)
        self.assertIsInstance(first['instance'],DraftId)
        self.assertEqual(first,self.open_app().execution(self.args))
        self.assertEqual(first['access']['access_mode'],'guest')
        with self.assertRaises(AppError):
            self.app.execution(dict(self.args,require_account=True))
        self.assertEqual(path.read_bytes(),before)
        rev = self.app.profiles.execute('profiles', {})['revision']
        self.app.profiles.execute('create_profile',dict(name='new', revision=rev))
        instance = self.app.execution(self.args)['instance']
        self.assertNotEqual(instance,first['instance'])
        self.assertNotIsInstance(instance,DraftId)
        self.assertEqual(instance,self.open_app().execution(self.args)['instance'])

    def test_installation_rotation_separates_jobs_while_keeping_settings(self):
        jid,_ = self.create()
        before = self.app.state
        self.marker.write_text(str(uuid.uuid4()),'ascii')
        fresh = self.open_app()
        self.assertNotEqual(before,fresh.state)
        self.assertEqual(self.execution['instance'],fresh.execution(self.args)['instance'])
        self.assertEqual(fresh.execute('job_status',dict(job_id=jid,profile='editor'))['exit_code'],16)
        self.assertEqual(fresh.execute('jobs',dict(profile='editor'))['data']['entries'],[])

    def test_worker_exception_redacted_before_persistence(self):
        store = self.app.store
        jid, token = self.create()
        store.claim(jid, token)
        fault = jobs._fault(OSError(PRIVATE))
        error = store.control(jid, error=fault)
        self.assertEqual(error['exit_code'], 10)
        output = [error, self.app.execute('job_log',dict(profile='editor',job_id=jid)),
                  self.app.execute('job_status',dict(profile='editor',job_id=jid))]
        self.assertNotIn(PRIVATE,json.dumps(output))
        for file in store.path.parent.glob(store.path.name+'*'):
            self.assertNotIn(PRIVATE.encode(),file.read_bytes())
