/* What a person does on a screen: press a button, fill its form, send it, approve. */
'use strict';

const hands = (t) => {
  const press = async (p, text) => { await p.locator('#main').getByRole('button', { name: text, exact: true }).first().click(); };
  const fill = async (p, values) => {
    await p.waitForFunction(() => document.querySelector('dialog'));
    for (const [name, v] of Object.entries(values)) {
      const inputs = p.locator(`dialog [name=${name}]`);
      const all = Array.isArray(v) ? v : [v];
      for (let i = 0; i < all.length; i += 1) {
        const input = inputs.nth(i);
        if (await input.evaluate((x) => x.tagName) === 'SELECT') {
          await p.waitForFunction(([n, k]) => { const s = document.querySelectorAll(`dialog [name=${n}]`)[k]; return !s.disabled && s.options.length > (s.multiple ? 0 : 1); }, [name, i]);
          await input.selectOption(all[i]);
        } else await input.fill(String(all[i]));
      }
    }
  };
  const send = async (p) => {
    await p.locator('dialog button[type=submit]').click();
    await p.waitForFunction(() => !document.querySelector('dialog') || [...document.querySelectorAll('dialog .formError')].some((x) => !x.hidden));
    const said = await p.locator('dialog .formError:not([hidden])').allTextContents();
    if (said.length) throw new Error(`refused: ${said} ${await p.locator('dialog').innerText()}`);
    await t.settle(p);
  };
  const answer = async (p, text, values = {}) => { await press(p, text); await fill(p, values); await send(p); };
  const status = (p) => p.locator('.pagehead .badge').first().innerText();
  const until = async (p, what) => { await p.waitForFunction((w) => new RegExp(w, 'i').test(document.querySelector('.pagehead .badge')?.textContent ?? ''), what); await t.settle(p); };
  const id = (p) => p.evaluate(() => location.hash.split('?')[0].split('/').at(-1));
  /** Every step of an approval, each by the Super Admin acting openly in that person's place. */
  const approve = async (p) => {
    for (let i = 0; i < 6 && (await status(p)) === 'Pending'; i += 1) await answer(p, 'Approve', { comment: 'Fine' });
    return status(p);
  };
  return { press, fill, send, answer, status, until, id, approve };
};
module.exports = { hands };
