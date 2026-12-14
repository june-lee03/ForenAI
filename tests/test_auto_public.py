import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from service import auto_public as ap
from service.classroom import publish, active_token_for_case, close_assignment

from classroom_fixture import make_case

SAMPLE = Path('case_classroom_test')

class AutoPublicTests(unittest.TestCase):
    def setUp(self):
        self.server = ap.PublicServer()
        self.addCleanup(self.server.stop)

    def test_missing_cloudflared(self):
        with patch.object(ap.shutil, 'which', return_value=None), patch.object(ap.subprocess, 'Popen') as spawn:
            with self.assertRaisesRegex(RuntimeError, 'cloudflared'):
                self.server.start()
            spawn.assert_not_called()

    def test_occupied_port_never_tunneled(self):
        with patch.object(ap.shutil, 'which', return_value='cloudflared'), patch.object(ap.socket, 'socket') as sock, patch.object(ap.subprocess, 'Popen') as spawn:
            sock.return_value.__enter__.return_value.bind.side_effect = OSError('busy')
            with self.assertRaisesRegex(RuntimeError, '8502'):
                self.server.start()
            spawn.assert_not_called()

    def test_start_reuse_and_stop(self):
        student, tunnel = Mock(), Mock()
        student.poll.return_value = tunnel.poll.return_value = None
        tunnel.stdout = io.BytesIO(b'https://test-demo.trycloudflare.com\nRegistered tunnel connection\n')
        with patch.object(ap.shutil, 'which', return_value='cloudflared'), patch.object(ap.socket, 'socket'), patch.object(ap.subprocess, 'Popen', side_effect=[student,tunnel]) as spawn, patch.object(self.server, '_healthy', return_value=True), patch.object(self.server, '_public_healthy', side_effect=[False, True]) as public_health:
            self.assertEqual(self.server.start(), 'https://test-demo.trycloudflare.com')
            self.assertEqual(self.server.start(), 'https://test-demo.trycloudflare.com')
            self.assertEqual(spawn.call_count, 2)
            self.assertEqual(public_health.call_count, 2)
            self.assertIn(str(ap.ROOT/'student_app.py'), spawn.call_args_list[0].args[0])
            self.assertIn('http://127.0.0.1:8502', spawn.call_args_list[1].args[0])
            self.server.stop()
            student.terminate.assert_called_once()
            tunnel.terminate.assert_called_once()
            self.assertIsNone(self.server.current())

    def test_student_start_failure_no_tunnel(self):
        student=Mock(); student.poll.return_value=1
        with patch.object(ap.shutil,'which',return_value='cloudflared'),patch.object(ap.socket,'socket'),patch.object(ap.subprocess,'Popen',return_value=student) as spawn:
            with self.assertRaisesRegex(RuntimeError,'학생 서버 실행 실패'):
                self.server.start()
            self.assertEqual(spawn.call_count,1)
            self.assertIsNone(self.server.student)

    def test_assignment_reuse_and_closed_assignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'test.sqlite3'
            sample=make_case(tmp)
            self.assertIsNone(active_token_for_case(sample.name,db))
            token=publish(sample,db)
            self.assertEqual(active_token_for_case(sample.name,db),token)
            close_assignment(token,db)
            self.assertIsNone(active_token_for_case(sample.name,db))

    def test_publish_and_link_reuses_existing_token(self):
        with patch.object(ap.SERVER,'start',return_value='https://test-demo.trycloudflare.com'),patch('service.classroom.active_token_for_case',return_value='a'*43),patch('service.classroom.publish') as publish_mock:
            token,url=ap.publish_case(SAMPLE)
            self.assertEqual(token,'a'*43)
            self.assertEqual(url,'https://test-demo.trycloudflare.com/?assignment='+'a'*43)
            publish_mock.assert_not_called()

    def test_publish_new_token(self):
        with patch.object(ap.SERVER,'start',return_value='https://test-demo.trycloudflare.com'),patch('service.classroom.active_token_for_case',return_value=None),patch('service.classroom.publish',return_value='b'*43) as publish_mock:
            token,url=ap.publish_case(SAMPLE)
            publish_mock.assert_called_once_with(SAMPLE)
            self.assertTrue(url.endswith(token))

    def test_tunnel_failure_no_assignment(self):
        with patch.object(ap.SERVER,'start',side_effect=RuntimeError('offline')),patch('service.classroom.publish') as publish_mock:
            with self.assertRaises(RuntimeError):
                ap.publish_case(SAMPLE)
            publish_mock.assert_not_called()
