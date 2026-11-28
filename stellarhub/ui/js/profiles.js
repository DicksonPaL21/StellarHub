/* StellarHub · Profiles: Normal, Gaming, Quiet (WP3), 3.0.0.
   The top bar's profile button and its popover (.pf-pop.on), Settings > Profiles
   (SH.settingsSections.profiles: the section is listed once this registers it), the palette's 3 actions. Engine:
   SH.engine('profiles', 'state' | 'candidates' | 'restore'), SH.job('profiles', 'apply', [name]); it tells every window
   SH.emit('profile', { active, calm, lite }), which core.js applies to SH.state before anything else.
   Empty until its package lands: StellarHub works as in 2.x without it. */
'use strict';
(() => {
})();
