const {test, expect} = require('@playwright/test');

const vendor = {
    '/npm/bootstrap@5.3.1/dist/css/bootstrap.min.css': require.resolve('bootstrap/dist/css/bootstrap.min.css'),
    '/npm/bootstrap@5.3.1/dist/js/bootstrap.bundle.min.js': require.resolve('bootstrap/dist/js/bootstrap.bundle.min.js'),
    '/npm/tabulator-tables@5/dist/js/tabulator.min.js': require.resolve('tabulator-tables/dist/js/tabulator.min.js'),
    '/npm/tabulator-tables@5/dist/css/tabulator.min.css': require.resolve('tabulator-tables/dist/css/tabulator.min.css'),
    '/npm/tabulator-tables@5/dist/css/tabulator_midnight.min.css': require.resolve('tabulator-tables/dist/css/tabulator_midnight.min.css'),
};

test.beforeEach(async ({page}) => {
    await page.route('https://**/*', async route => {
        const url = new URL(route.request().url());
        if (url.hostname === 'cdn.jsdelivr.net' && vendor[url.pathname]) {
            await route.fulfill({path: vendor[url.pathname], headers: {'access-control-allow-origin': '*'}});
        } else {
            await route.abort();
        }
    });
    await page.goto('/__browser_test_sign_in');
});

test('the course catalog table filters and preserves the selected view', async ({page}) => {
    await expect(page.getByRole('link', {name: 'browser-course', exact: true})).toBeVisible();
    await page.getByRole('button', {name: 'Table view'}).click();

    const course = page.locator('#courses-table').getByRole('link', {name: 'browser-course', exact: true});
    await expect(course).toBeVisible();
    await page.getByPlaceholder('Search courses...').pressSequentially('absent-course');
    await expect(course).toHaveCount(0);
    await page.getByRole('button', {name: 'Clear'}).click();
    await expect(course).toBeVisible();
    await page.reload();
    await expect(course).toBeVisible();
    await course.click();
    await expect(page).toHaveURL(/\/browser-course\/$/);
});

test('the course form rejects outside and prefix-only repository paths', async ({page}) => {
    await page.getByRole('link', {name: 'Create course', exact: true}).click();
    await expect(page.locator('#namespace_id')).toBeEnabled();
    await page.getByLabel('Namespace').selectOption({label: 'HSE (hse)'});
    await page.getByLabel('Unique Course Name').fill('browser-created');
    await page.getByLabel('Registration Secret').fill('fixture-registration');
    await page.getByLabel('GitLab Course Group').fill('hse/os');
    const publicRepo = page.getByLabel('GitLab Public Repo');
    const studentsGroup = page.getByLabel('GitLab Students Group');
    const submit = page.getByRole('button', {name: 'Create Course', exact: true});

    for (const prefix of ['hse', 'other/os', 'hse/os-extra']) {
        await publicRepo.fill(`${prefix}/public`);
        await studentsGroup.fill(`${prefix}/students`);
        await submit.click();
        await expect(publicRepo).toHaveClass(/is-invalid/);
        await expect(studentsGroup).toHaveClass(/is-invalid/);
        await expect(page).toHaveURL(/\/instance_admin\/courses\/new/);
    }

    await publicRepo.fill('hse/os/public');
    await studentsGroup.fill('hse/os/students');
    const created = page.waitForResponse(response =>
        response.request().method() === 'POST' && response.url().endsWith('/instance_admin/courses/new'));
    await submit.click();
    expect((await created).status()).toBe(302);
});

test('a gradebook edit preserves zero points and persists the solved flag', async ({page}) => {
    await page.goto('/browser-course/database');
    const row = page.locator('#database-table .tabulator-row').filter({hasText: 'browser-student'});
    const cell = row.locator('[tabulator-field="scores.add"]');

    for (const solved of [true, false]) {
        await expect(cell).toHaveText('0');
        await cell.click();
        const dialog = page.getByRole('dialog', {name: 'Edit Score for add'});
        await expect(dialog.getByLabel('Score', {exact: true})).toHaveValue('0');
        await dialog.getByLabel('Is solved').setChecked(solved);
        const saved = page.waitForResponse(response => response.url().endsWith('/database/update'));
        await dialog.getByRole('button', {name: 'Save changes'}).click();
        const response = await saved;
        expect(response.ok()).toBeTruthy();
        expect((await response.json()).success).toBe(true);
        await expect(dialog).toBeHidden();
        await expect(cell).toHaveCSS('font-weight', solved ? '700' : '400');
        await page.reload();
        await expect(cell).toHaveText('0');
        await expect(cell).toHaveCSS('font-weight', solved ? '700' : '400');
    }
});
