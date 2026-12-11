import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'

// The backend answers any unknown path with index.html, so the icon has to be a file Vite bundles into /assets.
test('the page has an SVG favicon that the build bundles', () => {
  const html = readFileSync(resolve(__dirname, '../index.html'), 'utf8')
  const href = html.match(/<link rel="icon" type="image\/svg\+xml" href="([^"]+)"/)?.[1]
  expect(href).toBe('/src/assets/favicon.svg')
  const file = resolve(__dirname, '..', href.slice(1))
  expect(existsSync(file)).toBe(true)
  expect(readFileSync(file, 'utf8')).toMatch(/^<svg xmlns="http:\/\/www.w3.org\/2000\/svg" viewBox="[^"]+"/)
})
