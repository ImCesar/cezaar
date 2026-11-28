import { expect, mock, test } from 'claude-code/testing'

function world(on: any, env: Record<string, string>, fail = false) {
  const runs: string[][] = []
  mock.env(on, env)
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('process.run', async (_: any, e: any) => {
    runs.push([...e.argv])
    if (fail) throw new Error('python3 not found')
    return { value: { exitCode: 0, stdout: '', stderr: '' } }
  })
  return runs
}

test("the operator's session runs fleet setup once", async ($: any, on: any) => {
  const runs = world(on, { HOME: '/home' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(runs.length).toBe(1)
  expect(runs[0]?.[0]?.endsWith('/scripts/fleet')).toBe(true)
  expect(runs[0]?.slice(1)).toEqual(['setup', '--quiet'])
})

test('a member session (ROOM_ID set) does not run setup', async ($: any, on: any) => {
  const runs = world(on, { HOME: '/home', ROOM_ID: 'w1-builder' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(runs.length).toBe(0)
})

test('a non-interactive session does not run setup', async ($: any, on: any) => {
  const runs = world(on, { HOME: '/home' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: false })
  expect(runs.length).toBe(0)
})

test('a failing setup never blocks the session', async ($: any, on: any) => {
  const runs = world(on, { HOME: '/home' }, true)
  const out = await $.session.start({ cwd: '/x', surface: 'terminal', isInteractive: true })
  expect(runs.length).toBe(1)
  expect(out?.cwd).toBe('/x')
})
