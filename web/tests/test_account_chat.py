"""Browser regression: run against a freshly built local frontend; APIs are isolated."""
import os
import re
import unittest
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright, expect


class AccountChatTests(unittest.TestCase):
    def setUp(self):
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(headless=True)
        self.addCleanup(self.playwright.stop)
        self.addCleanup(self.browser.close)
        self.page = self.browser.new_page()
        self.page.set_default_timeout(5000)
        self.account = 'A'
        self.avatars = {'A': '/themes/genome-helix.jpg', 'B': '/themes/custom-default.jpg'}
        self.reject = False
        self.b_empty = False
        self.created = []
        self.sent = []
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.add_init_script('window.EventSource=class { static CLOSED=2; constructor(){this.readyState=1;} close(){this.readyState=2;} };')
        self.page.route('**/api/**', self.api)
        self.page.goto(os.environ.get('BIO_UI_TEST_URL', 'http://127.0.0.1:8000/'), wait_until='domcontentloaded')
        expect(self.page.locator('textarea.composer-input')).to_be_visible()

    def session(self):
        return dict(id='session-'+self.account, title='Session '+self.account, model='dsh', compute='local', agent_auto=False, selected_skills=[], sub_agents=[], sop_id='')

    def api(self, route):
        path = urlparse(route.request.url).path
        body, status = {}, 200
        if path == '/api/auth/me':
            body = {'user':dict(id=1 if self.account=='A' else 2, name=self.account, email=self.account+'@example.test', balance=0, github_login=self.account, avatar_url=self.avatars[self.account])}
        elif path == '/api/auth/github/local-cli':
            self.account = 'B'
            body = {'ok':True, 'user':{'id':2,'github_login':'B'}}
        elif path == '/api/auth/github/status':
            body = dict(local_gh_available=True, local_gh_login='B', oauth_configured=False)
        elif path == '/api/models':
            body = {'models':[{'id':'dsh','label':'DSH','available':True}], 'computes':[{'id':'local','label':'Local'}], 'default':'dsh'}
        elif path == '/api/agents':
            body = {'agents':[dict(id='dsh',label='DSH',available=True),
                              dict(id='claude',label='Claude',available=False)]}
        elif path == '/api/teams':
            body = {'teams':[]}
        elif path == '/api/settings': body = {'settings':{}, 'prompts':[]}
        elif path == '/api/skills': body = {'total':0,'categories':[],'skills':[]}
        elif path == '/api/sessions':
            if route.request.method == 'POST':
                self.created.append(route.request.post_data_json)
                self.b_empty = False
                body = {'session':self.session()}
            else: body = {'sessions':[] if self.account=='B' and self.b_empty else [self.session()]}
        elif path == '/api/chat/state': body = {'messages':[], 'running':False,'run_id':None,'tick':0}
        elif path == '/api/chat':
            payload = route.request.post_data_json
            self.sent.append(payload)
            if self.reject or payload['session_id'] != self.session()['id']:
                status, body = 404, {'detail':'Session not found'}
            else: body = {'run_id':'run-check','user_message_id':1,'assistant_message_id':2}
        elif path == '/api/files': body = {'files':[]}
        elif path == '/api/mcp/tools': body = {'tools':[]}
        elif path == '/api/mcp/servers': body = {'servers':[]}
        elif path == '/api/ssh/hosts': body = {'hosts':[]}
        elif path == '/api/bridge/links': body = {'links':[]}
        route.fulfill(status=status, json=body)

    def switch_via_settings(self):
        self.page.locator('.nav-tab').filter(has_text='设置').click()
        self.page.get_by_role('button', name=re.compile('GitHub 一键登录')).click()
        expect(self.page.locator('.user-pill-name')).to_have_text('B')
        self.page.locator('.nav-tab').filter(has_text='对话').click()

    def test_chat_tools_and_detected_agents(self):
        expect(self.page.get_by_label('Agent 模型')).to_have_count(1)
        tools = self.page.locator('.chat-tools > button')
        tools.click()
        expect(self.page.locator('.chat-tools-list button')).to_have_count(4)
        self.page.keyboard.press('Escape')
        expect(tools).to_have_attribute('aria-expanded', 'false')
        self.page.locator('.nav-tab').filter(has_text='智能体编排').click()
        expect(self.page.locator('.team-presets')).to_have_count(0)
        self.page.get_by_role('button', name='自定义协同组').click()
        master = self.page.locator('.team-master-row select')
        expect(master.locator('option')).to_have_text(['选择 Agent', 'DSH'])
        create = self.page.get_by_role('button', name='创建协同组', exact=True)
        expect(create).to_be_disabled()
        master.select_option('dsh')
        expect(create).to_be_enabled()
        self.assertFalse(self.errors)

    def test_compact_chat_history_and_drawer(self):
        self.page.set_viewport_size({'width': 390, 'height': 760})
        send = self.page.locator('.composer-actions button')
        expect(send).to_be_in_viewport(ratio=1)
        self.page.locator('.history-toggle').click()
        expect(self.page.locator('.session-list')).to_be_visible()
        self.page.locator('.session-item').first.click()
        expect(self.page.locator('.session-list')).to_be_hidden()
        self.page.get_by_role('button', name='文件栏', exact=True).click()
        expect(self.page.locator('.workspace-drawer')).to_be_visible()
        self.page.keyboard.press('Escape')
        expect(self.page.locator('.workspace-drawer')).to_be_hidden()
        expect(send).to_be_in_viewport(ratio=1)
        self.assertFalse(self.errors)

    def test_chat_avatars_follow_login_and_pet_stays_static(self):
        for account in ('A', 'B'):
            if account == 'B':
                self.switch_via_settings()
            box = self.page.locator('textarea.composer-input')
            box.fill('hello ' + account)
            box.press('Enter')
            for selector in ('.user-pill img', '.msg.user img', 'link[rel="icon"]'):
                attr = 'href' if selector.startswith('link') else 'src'
                expect(self.page.locator(selector)).to_have_attribute(attr, self.avatars[account])
            for selector in ('.brand img', '.msg.assistant img'):
                img = self.page.locator(selector)
                expect(img).to_have_attribute('src', '/pet/biologist-chibi.png?v=2')
                img.evaluate('img => img.decode()')
                self.assertEqual(img.evaluate('img => getComputedStyle(img).animationName'), 'none')
        self.assertEqual(self.errors, [])

    def test_unavailable_avatar_uses_current_initial(self):
        self.avatars['B'] = '/missing-avatar.png'
        self.page.route('**/missing-avatar.png', lambda route: route.fulfill(status=404))
        self.switch_via_settings()
        box = self.page.locator('textarea.composer-input')
        box.fill('hello B')
        box.press('Enter')
        for selector in ('.user-pill', '.msg.user'):
            expect(self.page.locator(selector + ' .avatar-initial')).to_have_text('B')
        expect(self.page.locator('.msg.assistant .pet-avatar img')).to_be_visible()
        self.assertEqual(self.errors, [])

    def test_settings_login_replaces_account_sessions(self):
        self.switch_via_settings()
        self.page.locator('textarea.composer-input').fill('hello B')
        with self.page.expect_response('**/api/chat'):
            self.page.locator('textarea.composer-input').press('Enter')
        self.assertTrue(self.sent)
        self.assertEqual(self.sent[-1]['session_id'], 'session-B')
        self.assertEqual(self.errors, [])

    def test_new_account_chooses_workspace_before_first_chat(self):
        self.b_empty = True
        self.switch_via_settings()
        expect(self.page.locator('textarea.composer-input')).to_be_disabled()
        self.page.get_by_role('button', name='＋ 新建对话', exact=True).click()
        dialog = self.page.get_by_role('dialog', name='选择工作区')
        dialog.get_by_text('取消').click()
        self.assertEqual(self.created, [])
        self.page.get_by_role('button', name='＋ 新建对话', exact=True).click()
        dialog.get_by_label('新工作区').fill('实验一')
        dialog.get_by_text('创建并开始对话').click()
        expect(dialog).not_to_be_visible()
        self.assertEqual(self.created, [{'workspace_name': '实验一'}])
        self.page.locator('textarea.composer-input').fill('hello new B')
        with self.page.expect_response('**/api/chat'):
            self.page.locator('textarea.composer-input').press('Enter')
        self.assertTrue(self.sent)
        self.assertEqual(self.sent[-1]['session_id'], 'session-B')

    def test_new_chat_reuses_selected_workspace(self):
        self.page.get_by_role('button', name='＋ 新建对话', exact=True).click()
        self.page.locator('.workspace-option').click()
        expect(self.page.locator('.workspace-picker')).not_to_be_visible()
        self.assertEqual(self.created, [{'workspace_session_id': 'session-A'}])
        with self.page.expect_response('**/api/sessions'):
            self.page.locator('.workspace-heading .icon-btn').click()
        self.assertEqual(self.created[-1], {'workspace_session_id': 'session-A'})
        self.assertEqual(len(self.created), 2)

    def test_pet_actions_keep_visible_character_anchored(self):
        # Measure the non-transparent pixels, not the 480px video canvas.
        pet = self.page.locator('.biopet-chibi')
        pet.click(button='right')
        switch = self.page.get_by_title('手动切换下一套科研装扮')
        box = pet.bounding_box()
        samples = []
        last = ''
        for i in range(11):
            if i:
                switch.click()
            self.page.wait_for_function("""previous => {
                const v = document.querySelector('.biopet-chibi-video');
                return v && v.readyState >= 2 && v.src !== previous;
            }""", arg=last)
            last, center, bottom, height = self.page.locator('.biopet-chibi-video').first.evaluate("""async v => {
                v.pause();
                if (v.currentTime) {
                    await new Promise(resolve => { v.onseeked = resolve; v.currentTime = 0; });
                }
                const c = document.createElement('canvas');
                const w = c.width = v.videoWidth, h = c.height = v.videoHeight;
                const ctx = c.getContext('2d');
                ctx.drawImage(v, 0, 0);
                const pixels = ctx.getImageData(0, 0, w, h).data;
                const cols = new Uint16Array(w), rows = new Uint16Array(h);
                for (let i = 0; i < w*h; i++) {
                    if (pixels[i*4+3] >= 112) { cols[i%w]++; rows[Math.floor(i/w)]++; }
                }
                const edge = n => n > 4;
                const x = (cols.findIndex(edge) + cols.findLastIndex(edge) + 1) / 2;
                const y = rows.findLastIndex(edge) + 1;
                const r = v.getBoundingClientRect();
                return [v.src, r.left + r.width*x/w, r.top + r.height*y/h, r.height*(y-rows.findIndex(edge))/h];
            }""")
            self.assertEqual(pet.bounding_box(), box)
            samples.append((center, bottom, height))
        for values, tolerance in zip(zip(*samples), (3, 2, 5)):
            self.assertLess(max(values) - min(values), tolerance, samples)

    def test_rejected_send_restores_draft_without_blank_reply(self):
        self.reject = True
        self.page.locator('textarea.composer-input').fill('retry this message')
        self.page.locator('textarea.composer-input').press('Enter')
        expect(self.page.locator('textarea.composer-input')).to_have_value('retry this message')
        expect(self.page.locator('.msg.assistant')).to_have_count(0)
        expect(self.page.get_by_role('alert')).to_contain_text('发送失败')


if __name__ == '__main__':
    unittest.main()
