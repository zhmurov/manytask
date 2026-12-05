import {test, expect} from '@playwright/test';

for (const variant of ['jinja', 'gravity'] as const) {
  test.describe(variant, () => {
    test.use({baseURL: variant === 'gravity' ? 'http://127.0.0.1:8188' : 'http://127.0.0.1:8187'});

    test('catalog views, filters, links and browser history', async ({page}) => {
      await page.request.get('/__fixture/session/student');
      await page.goto('/');
      await expect(page.getByRole('heading', {name: 'List of courses'})).toBeVisible();
      await page.getByRole('button', {name: 'Show completed courses'}).click();
      await expect(page.getByRole('link', {name: 'archives'})).toBeVisible();
      await page.getByRole('button', {name: 'Hide completed courses'}).click();
      await expect(page.getByRole('link', {name: 'archives'})).toBeHidden();

      // Shared browser behavior adapted from the catalog scenarios in #1120.
      await page.getByRole('button', {name: 'Table view'}).click();
      const search = page.getByPlaceholder('Search courses...').filter({visible: true});
      await search.pressSequentially('акщтеутв');
      // Chromium inserts non-US characters without keyup in Playwright. The Jinja listener uses keyup.
      await search.press('End');
      await expect(page.getByRole('link', {name: 'frontend'})).toBeVisible();
      await expect(page.getByRole('link', {name: 'algorithms'})).toBeHidden();
      await page.getByRole('button', {name: 'Clear'}).click();
      const status = variant === 'gravity' ? page.getByLabel('Course status') : page.locator('#courses-status-filter');
      await status.selectOption('finished');
      await expect(page.getByRole('link', {name: 'archives'})).toBeVisible();
      await expect(page.getByRole('link', {name: 'frontend'})).toBeHidden();

      await page.reload();
      await expect(page.getByRole('button', {name: 'List view'})).toBeVisible();
      await page.getByRole('link', {name: 'frontend'}).focus();
      // Intercept the target so this scenario depends on the catalog and its generated link only.
      await page.route('**/frontend/', route => route.fulfill({body: 'Course'}));
      await page.keyboard.press('Enter');
      await expect(page).toHaveURL(/\/frontend\/$/);
    });

    test('mobile theme control and server role remain available', async ({page}) => {
      await page.setViewportSize({width: 390, height: 844});
      await page.request.get('/__fixture/session/owner');
      await page.goto('/');
      await expect(page.getByRole('link', {name: 'Create course'})).toBeVisible();
      await page.locator('.nav-user-menu').click();
      await page.getByRole('link', {name: 'Dark Theme'}).click();
      await expect(page.locator('html')).toHaveAttribute('data-bs-theme', 'dark');
      await expect(page.getByRole('heading', {name: 'List of courses'})).toBeVisible();

      if (variant === 'gravity') {
        await expect(page.locator('.catalog-header img')).toHaveAttribute('src', /manytask-full-dark/);
        const firstLink = page.getByRole('link', {name: 'frontend'});
        await firstLink.focus();
        await page.keyboard.press('Shift+Tab');
        await page.keyboard.press('Tab');
        await expect(firstLink).toBeFocused();
        await expect(firstLink).toHaveCSS('outline-style', 'solid');
        await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
      }

      await page.reload();
      await expect(page.locator('html')).toHaveAttribute('data-bs-theme', 'dark');
      await page.locator('.nav-user-menu').click();
      await page.getByRole('link', {name: 'Light Theme'}).click();
      await expect(page.locator('html')).toHaveAttribute('data-bs-theme', 'light');
    });
  });
}
