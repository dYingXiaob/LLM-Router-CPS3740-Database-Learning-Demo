const { chromium } = require(process.env.PW_LIB || 'playwright');
const { randomBytes } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const base = process.env.CPS3740_DEMO_URL || 'http://127.0.0.1:8000';
assert(['localhost', '127.0.0.1', '[::1]'].includes(new URL(base).hostname), 'Use an isolated local demo.');
const output = path.resolve(process.env.CPS3740_EVIDENCE_DIR || 'classroom-capture');
const gui = path.join(output, 'gui');
const api = path.join(output, 'api');
const log = ['node evidence/gui/capture.cjs', 'Screenshots are from the running UI.'];
const adminPassword = process.env.CPS3740_ADMIN_PASSWORD;
const adminName = process.env.CPS3740_ADMIN || 'classroom_admin';
assert(adminPassword, 'Set CPS3740_ADMIN_PASSWORD for the local demo administrator.');
for (const dir of [gui, api, path.join(output, 'tests')]) fs.mkdirSync(dir, { recursive: true });
assert(!fs.existsSync(path.join(api, 'mock-http.json')), 'Choose a new evidence directory.');

async function main() {
  const browser = await chromium.launch({
    executablePath: process.env.PW_BROWSER || undefined,
    headless: true,
  });
  try {
    const context = await browser.newContext({
      viewport: { width: 1440, height: 800 },
      deviceScaleFactor: 1.5,
      locale: 'en-US',
    });
    const page = await context.newPage();
    page.setDefaultTimeout(12000);
    page.on('pageerror', (e) => log.push('Browser error: ' + e.message));
    const snap = async (name, loc = null) => {
      await page.evaluate(() => document.fonts.ready);
      const filename = path.join(gui, name + '.png');
      if (loc) await loc.screenshot({ path: filename, animations: 'disabled' });
      else await page.screenshot({ path: filename, animations: 'disabled', fullPage: true });
      const overflow = await page.evaluate(() => [
        document.documentElement.scrollWidth - innerWidth,
        ...Array.from(document.querySelectorAll('.table-scroll'), (n) => n.scrollWidth - n.clientWidth),
      ]);
      log.push(
        name +
          ' | ' +
          new URL(page.url()).pathname +
          new URL(page.url()).search +
          ' | ' +
          (await page.locator('html').getAttribute('lang')) +
          ' | layout overflow in px (document, tables): ' +
          overflow.join(','),
      );
    };
    const setLang = async (lang) => {
      await page.locator('.language-selector button[value="' + lang + '"]').click();
      await page.waitForFunction((l) => document.documentElement.lang === l, lang);
      const cookies = await context.cookies();
      const preference = cookies.find((c) => c.name === 'django_language');
      assert.equal(preference.value, lang);
      assert(preference.expires > Date.now() / 1000 + 300 * 86400);
    };
    await page.goto(base + '/login/');
    await snap('01-login-en', page.locator('.auth'));
    await setLang('zh-hans');
    await snap('02-login-zh');
    await setLang('en');
    await page.getByRole('link', { name: 'Register an account' }).click();
    await snap('03-registration-en');
    await setLang('zh-hans');
    await snap('04-registration-zh');
    await setLang('en');
    const password = randomBytes(22).toString('hex') + 'aA!';
    const username = process.env.CPS3740_LEARNER || 'classroom_learner';
    await page.locator('#id_username').fill(username);
    await page.locator('#id_password1').fill(password);
    await page.locator('#id_password2').fill(password);
    await page.getByRole('button', { name: 'Register and sign in' }).click();
    await page.waitForURL('**/console/keys/');
    await setLang('zh-hans');
    await snap('05-member-zh');
    await setLang('en');
    await page.getByRole('link', { name: 'Issue a key' }).click();
    await page.locator('#id_name').fill('Classroom demonstration');
    await page.getByRole('button', { name: 'Issue key', exact: true }).click();
    const secret = await page.locator('#secret').inputValue();
    assert(secret.startsWith('llmr_'));
    const receipt = page.url();
    await setLang('zh-hans');
    assert.equal(await page.locator('#secret').inputValue(), secret);
    await setLang('en');
    assert.equal(await page.locator('#secret').inputValue(), secret);
    assert.equal(page.url(), receipt);
    await page.reload();
    assert.equal(await page.locator('#secret').inputValue(), '');
    assert(!(await page.content()).includes(secret));
    log.push(
      'Issued key remained visible across two language switches. Refresh showed its prefix only. No key screenshot or raw authorization header was saved.',
    );
    // The selected upstream is checked from the administrator console before any API call.
    const adminContext = await browser.newContext({
      viewport: { width: 1440, height: 810 },
      deviceScaleFactor: 1.5,
      locale: 'en-US',
    });
    const admin = await adminContext.newPage();
    await admin.goto(base + '/login/');
    await admin.locator('#id_username').fill(adminName);
    await admin.locator('#id_password').fill(adminPassword);
    await admin.getByRole('button', { name: 'Sign in', exact: true }).click();
    await admin.waitForURL('**/console/logs/');
    await admin.getByRole('link', { name: 'Upstream accounts', exact: true }).click();
    const selected = admin
      .locator('tbody tr')
      .filter({ has: admin.locator('.pill.success', { hasText: 'Current' }) });
    assert.equal(await selected.locator('.pill.mock').innerText(), 'Mock');
    assert.equal(await selected.locator('td').nth(3).innerText(), 'Success');
    const data = {
      model: 'gpt-5.2',
      input: 'Say hello for the CPS3740 classroom demonstration.',
      stream: false,
    };
    const modelList = await context.request.get(base + '/v1/models', {
      headers: { Authorization: 'Bearer ' + secret },
    });
    assert.equal(modelList.status(), 200);
    assert((await modelList.json()).data.some((m) => m.id === data.model));
    const requests = [];
    for (const stream of [false, true]) {
      const res = await context.request.post(base + '/v1/responses', {
        headers: { Authorization: 'Bearer ' + secret },
        data: { ...data, stream },
      });
      assert.equal(res.status(), 200);
      const headers = res.headers();
      assert(headers['x-request-id']);
      const response = stream ? await res.text() : await res.json();
      if (stream) assert(response.includes('event: response.completed'));
      else assert.equal(response.status, 'completed');
      const file = stream ? 'mock-sse.txt' : 'mock-json.json';
      fs.writeFileSync(path.join(api, file), stream ? response : JSON.stringify(response, null, 2) + '\n');
      requests.push({
        method: 'POST',
        path: '/v1/responses',
        request: { ...data, stream },
        http_status: res.status(),
        content_type: headers['content-type'],
        request_id: headers['x-request-id'],
        cache_control: headers['cache-control'],
        body_file: file,
      });
    }
    fs.writeFileSync(
      path.join(api, 'mock-http.json'),
      JSON.stringify({ upstream: 'Mock', account: username, requests }, null, 2) + '\n',
    );
    await page.getByRole('link', { name: 'Back to API keys', exact: true }).click();
    await page.getByRole('link', { name: 'Access logs', exact: true }).click();
    await snap('06-member-logs-en');
    const id = requests[0].request_id;
    await page.locator('a[title="' + id + '"]').click();
    assert((await page.locator('dl').innerText()).includes(id));
    await snap('07-mock-request-en');
    const logURL = page.url();
    await page.getByRole('link', { name: 'View matching bill' }).click();
    assert((await page.locator('dl').innerText()).includes(id));
    await snap('08-mock-bill-en');
    // Reuse the ordinary browser after logout so persistence is observed across roles.
    await setLang('zh-hans');
    assert.equal(await page.locator('#detail-back').getAttribute('href'), logURL);
    await page.locator('#detail-back').click();
    await page.waitForURL(logURL);
    assert.equal(await page.locator('html').getAttribute('lang'), 'zh-hans');
    log.push('After switching languages on the bill, Back returned to the originating access log.');
    await page.getByRole('button', { name: '退出', exact: true }).click();
    await page.waitForURL('**/login/');
    assert.equal(await page.locator('html').getAttribute('lang'), 'zh-hans');
    await page.locator('#id_username').fill(adminName);
    await page.locator('#id_password').fill(adminPassword);
    await page.getByRole('button', { name: '登录', exact: true }).click();
    await page.waitForURL('**/console/logs/');
    assert.equal(await page.locator('html').getAttribute('lang'), 'zh-hans');
    await setLang('en');
    await snap('09-admin-main-en');
    assert(
      await page.locator('.table-scroll').evaluate((el) => el.scrollWidth === el.clientWidth),
      'Admin table should fit this desktop viewport.',
    );
    for (const [name, label] of [
      ['users', 'Users'],
      ['models', 'Models'],
      ['upstreams', 'Upstream accounts'],
      ['keys', 'API keys'],
      ['bills', 'Simulated bills'],
      ['logs', 'Access logs'],
    ]) {
      await page.locator('.sidebar').getByRole('link', { name: label, exact: true }).click();
      assert.equal(await page.locator('h1').innerText(), label);
      await page.locator('tbody .row-actions a').first().click();
      assert((await page.locator('h1').innerText()).includes('details'));
      log.push('Admin list and detail: ' + name + ' ' + new URL(page.url()).pathname);
    }
    await page.locator('.sidebar').getByRole('link', { name: 'Models', exact: true }).click();
    const modelRow = page.locator('tbody tr').filter({ hasText: 'gpt-5.2' }).first();
    await modelRow.getByRole('link', { name: 'Edit', exact: true }).click();
    await snap('10-models-continuous-en');
    await page.locator('.sidebar').getByRole('link', { name: 'User Usage', exact: true }).click();
    await snap('11-user-usage-en');
    await setLang('zh-hans');
    await snap('12-user-usage-zh');
    await setLang('en');
    await page.locator('.sidebar').getByRole('link', { name: 'Model Usage', exact: true }).click();
    await snap('13-model-usage-en');
    await setLang('zh-hans');
    await snap('14-model-usage-zh');
    await setLang('en');
    const filtered = base + '/console/logs/?source=mock&status=success&page=1';
    await page.goto(filtered);
    await snap('15-language-en');
    await setLang('zh-hans');
    assert.equal(page.url(), filtered);
    await page.reload();
    assert.equal(page.url(), filtered);
    assert.equal(await page.locator('#id_status').inputValue(), 'success');
    assert.equal(await page.locator('#id_source').inputValue(), 'mock');
    await snap('16-language-zh');
    await setLang('en');
    await page.setViewportSize({ width: 390, height: 844 });
    for (const pathname of ['/console/logs/', '/console/usage/models/', '/console/users/?mode=create']) {
      await page.goto(base + pathname);
      const width = await page.evaluate(() => document.documentElement.scrollWidth);
      assert(width <= 390, pathname + ' document overflows to ' + width);
      log.push('390 px layout: ' + pathname + ' | no document overflow; wide tables scroll independently.');
    }
    assert(!log.some((line) => line.startsWith('Browser error:')));
    log.push(
      'Chrome ' +
        browser.version() +
        ' | Playwright ' +
        require((process.env.PW_LIB || 'playwright') + '/package.json').version +
        ' | All browser assertions passed.',
    );
  } finally {
    await browser.close();
  }
}
main()
  .then(() => {
    log.push('Exit status: 0');
    fs.writeFileSync(path.join(output, 'tests', '11-browser.txt'), log.join('\n') + '\n');
    console.log(log.slice(-5).join('\n'));
  })
  .catch((e) => {
    log.push('Failure: ' + e.message, 'Exit status: 1');
    fs.writeFileSync(path.join(output, 'tests', '11-browser.txt'), log.join('\n') + '\n');
    console.error(e.message);
    process.exitCode = 1;
  });
