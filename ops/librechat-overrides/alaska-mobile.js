/**
 * TODO: LibreChat#4891 workaround. Remove this file once LibreChat pads its
 * composer for the iOS bottom safe area itself (see TODO.md → "Reporting it
 * upstream"). Everything belonging to this workaround is tagged
 * "TODO: LibreChat#4891": grep for it to remove it all.
 *
 * What it does: in the iOS home-screen app (standalone display mode), LibreChat
 * docks the chat composer flush to the physical bottom edge, so its square bottom
 * corners are clipped by the rounded display and its controls sit in the
 * home-indicator zone. This pads the composer by env(safe-area-inset-bottom).
 *
 * Loaded by a <script> tag that scripts/patch_librechat_index.sh injects into
 * LibreChat's index.html, served from /alaska/alaska-mobile.js (mounted in
 * docker-compose.override.yml). Does nothing outside standalone mode, and
 * becomes a harmless no-op if LibreChat's markup changes so nothing matches.
 */
(function () {
  var standalone =
    window.matchMedia('(display-mode: standalone)').matches ||
    window.navigator.standalone === true;
  if (!standalone) return;

  // TODO: LibreChat#4891 workaround. Top safe area. The viewport tag's
  // viewport-fit=cover (added by patch_librechat_index.sh so the bottom inset
  // above isn't 0) also lets the page run under the status bar and Dynamic
  // Island, which hid LibreChat's header. Pad the app's root layout box by
  // env(safe-area-inset-top). That box is the
  // <div class="flex" style="height: calc(100dvh - <banner>px)"> under #root;
  // LibreChat's border-box sizing keeps it within the screen, so nothing scrolls.
  var style = document.createElement('style');
  style.setAttribute('data-alaska', 'LibreChat#4891');
  style.textContent =
    '#root div.flex[style*="100dvh"] { padding-top: env(safe-area-inset-top, 0px); }';
  document.head.appendChild(style);

  var MARK = 'data-alaska-safe-area';
  var queued = false;

  // The composer surface: the nearest ancestor of the textarea with rounded top
  // corners and square bottom corners, which is how LibreChat docks it to the
  // bottom edge. Matched by shape, not class names: those are generated utility
  // classes that change between releases.
  function findDock(el) {
    for (el = el && el.parentElement; el && el !== document.body; el = el.parentElement) {
      var cs = getComputedStyle(el);
      if (parseFloat(cs.borderTopLeftRadius) > 0 && parseFloat(cs.borderBottomLeftRadius) === 0) {
        return el;
      }
    }
    return null;
  }

  function apply() {
    queued = false;
    var dock = findDock(document.querySelector('[data-testid="text-input"]'));
    if (!dock || dock.hasAttribute(MARK)) return;
    var base = getComputedStyle(dock).paddingBottom;
    dock.style.paddingBottom = 'calc(' + base + ' + env(safe-area-inset-bottom, 0px))';
    dock.setAttribute(MARK, '');
  }

  // LibreChat is a single-page app: the composer re-mounts between chats, so
  // re-check (at most once per frame) whenever the DOM changes.
  new MutationObserver(function () {
    if (!queued) {
      queued = true;
      requestAnimationFrame(apply);
    }
  }).observe(document.documentElement, { childList: true, subtree: true });
  apply();
})();
