import {readFile} from 'node:fs/promises';
import {test, expect} from '@playwright/test';

test.use({baseURL: 'http://127.0.0.1:8190'});

test('gradebook pages, saves and exports all rows with #1266 semantics', async ({page}) => {
  await page.request.get('/__fixture/session/teacher');
  await page.goto('/frontend/database');
  await expect(page.getByText(/^250 students. Page 1 of 10/)).toBeVisible();
  await page.getByRole('button', {name: 'Next page'}).click();
  await expect(page.getByText(/Page 2 of 10/)).toBeVisible();

  await page.getByLabel('Search students').fill('student-002');
  const score = page.getByRole('button', {name: 'Edit score lab.1 for student-002'});
  await score.focus();
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Score', {exact: true}).fill('7');
  await dialog.getByLabel('Is solved').check();
  await dialog.getByRole('button', {name: 'Save', exact: true}).click();
  await expect(dialog).toBeHidden();
  await expect(score).toBeFocused();
  await expect(score).toHaveText('7');

  const grade = page.getByRole('button', {name: 'Edit grade for student-002'});
  await grade.click();
  await dialog.getByLabel('Grade', {exact: true}).fill('4');
  await dialog.getByRole('button', {name: 'Save', exact: true}).click();
  await expect(grade).toHaveText('4 *');
  await grade.click();
  await dialog.getByRole('button', {name: 'Clear override'}).click();
  await expect(grade).toHaveText('0');

  const comment = page.getByRole('button', {name: 'Edit comment for student-002'});
  await comment.click();
  await dialog.getByLabel('Comment', {exact: true}).fill('Saved, "quoted"\nSecond line');
  await dialog.getByRole('button', {name: 'Save', exact: true}).click();
  await expect(comment).toHaveText('Saved, "quoted" Second line');

  async function download() {
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('button', {name: 'Download CSV'}).click(),
    ]);
    return readFile(await download.path(), 'utf8');
  }
  const expanded = await download();
  expect(expanded).toContain('"scores.lab.1"');
  expect(expanded).toMatch(/"student-000","2","0","First, ""quoted""\nSecond line","0"/);
  expect(expanded).toMatch(/"student-001","2","0","","","2"/);
  expect(expanded).toMatch(/"student-002","9","0","Saved, ""quoted""\nSecond line","7"/);
  expect(expanded).toContain('"student-249"');
  await page.getByRole('button', {name: 'Collapse week-0', exact: true}).click();
  const collapsed = await download();
  expect(collapsed).toContain('"week-0_collapsed"');
  expect(collapsed).not.toContain('"scores.lab.1"');
  expect(collapsed).toMatch(/"student-002","9","0","Saved, ""quoted""\nSecond line","9"/);
});

test('student sees public columns and writes enforce Flask CSRF and role', async ({page}) => {
  await page.request.get('/__fixture/session/student');
  await page.goto('/frontend/database');
  await expect(page.getByText(/^249 students/)).toBeVisible();
  await expect(page.getByRole('columnheader', {name: 'Comment'})).toHaveCount(0);
  await expect(page.getByRole('button', {name: /Edit score/})).toHaveCount(0);
  const settings = JSON.parse((await page.locator('#gravity-gradebook-data').textContent())!);
  const data = {username: 'student-002', comment: 'Unauthorized'};
  const noToken = await page.request.post(settings.writes.comment, {data});
  expect(noToken.status()).toBe(400);
  const noRole = await page.request.post(settings.writes.comment, {data, headers: {'X-CSRFToken': settings.csrf}});
  expect(noRole.status()).toBe(403);
  const otherCourse = await page.request.get('/algorithms/database');
  expect(await otherCourse.text()).not.toContain('gravity-gradebook-data');
  await page.getByRole('link', {name: 'Open Tabulator gradebook'}).click();
  await expect(page.locator('#database-table')).toBeVisible();
});
