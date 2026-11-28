// The app-fleet mod: keeps the install current. The operator's own sessions run `fleet setup`, which
// links `fleet` into ~/.local/bin for a plugin install and repoints it after a plugin update.
// Member sessions (ROOM_ID set) skip it, so a team doesn't race on it.
import type { Register } from 'claude-code'

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    if (e.isInteractive && !(await $.env.get('ROOM_ID'))) {
      try {
        await $.process.run([`${$.plugin.root}/scripts/fleet`, 'setup', '--quiet'])
      } catch {
        // best effort: `fleet setup` can always be run by hand
      }
    }
    return next(e)
  })
}
