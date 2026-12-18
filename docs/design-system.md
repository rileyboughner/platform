# Shared design system (Dec 18 2026)
Apps: Reel, Weave, Practice, Platform (desk dashboard, renamed 2026-12-18), Beast.
Universal settings: Platform gear sheet controls accent/glass/radius/night-mode/auto-return for the fleet; persisted server-side, served at Platform `GET /api/settings` (tokens included). Fleet apps consume server-side (https pages cannot fetch the tailnet http origin). Platform applies live; other apps pending server-side wiring.
Tokens: bg #121212, surface #18181a, glass rgba(255,255,255,.06)+blur, border rgba(255,255,255,.08), text #fff, muted #a7a7a7, accent #1ed760 (black text on accent), radius cards 16 / buttons 12 / pills 999, system-ui font, spacing 8/12/16/24.
Top bar 56px surface/glass + hairline border, nav muted, active white + green underline. Primary green/black, secondary glass, toggles/sliders green, settings glass rows with dividers, cards glass/surface 16px.
Exceptions: dashboard seamless + dynamic dotfiles theme variables; categorical data colors (Beast disciplines, Practice instruments, semantic amber/red); Weave alternate themes keep green accent+glass.
