import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
const dockerfile = readFileSync(resolve(here, '../../Dockerfile'), 'utf8')
const composeYml = readFileSync(resolve(here, '../../../docker-compose.yml'), 'utf8')

// These read the real files directly (via Node fs, bypassing Vite's project
// root restriction), so a future edit reverting the fix fails here.
describe('frontend API URL configuration', () => {
  it('Dockerfile defaults VITE_API_URL to a same-origin relative path, not an absolute host:port', () => {
    expect(dockerfile).toMatch(/ARG VITE_API_URL=\/api\b/)
    expect(dockerfile).not.toMatch(/VITE_API_URL=http:\/\/localhost/)
  })
})

describe('docker-compose.yml frontend service', () => {
  it('passes VITE_API_URL as a build arg, not a runtime environment variable', () => {
    // Vite bakes VITE_* vars in at `npm run build` time; setting them under
    // a running container's `environment:` does nothing (nginx never reads
    // them), so this was previously a silent no-op no matter what a user
    // set in .env.
    const frontendBlock = composeYml.slice(composeYml.indexOf('\n  frontend:'), composeYml.indexOf('\nvolumes:'))
    expect(frontendBlock).toMatch(/args:\s*\n\s*VITE_API_URL:/)
    expect(frontendBlock).not.toMatch(/environment:\s*\n\s*VITE_API_URL:/)
  })
})
