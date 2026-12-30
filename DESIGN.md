# Design System (Irreducible Judgment Only)

Checkable rules (forbidden patterns, min 12px font, 4/8/10px radii, gated `:hover`, no mobile `backdrop-filter: blur`, no `>=28px` shadows, no non-unit `step` on number inputs, pure B&W e-ink) are enforced by `tests/test_design_rules_gate.py`.

- **Creative North Star:** Quiet, sharp private study — scannable at a glance, calm for longform reading.
- **Dual Polarity:** Desktop (`>=769px`) stays dark command console (accent `#E6F23A` with `#14150A` text); Mobile (`<=768px`) stays warm mineral paper (accent `#0E7C70` with `#FFFFFF` text, min touch target `44px`). Never mix via `prefers-color-scheme`.
- **Hierarchy & Surfaces:** Use `1px` hairlines and subtle tonal steps rather than drop shadows or nested cards. Keep Daily Briefing as a finite 5-item ledger (70/30 desktop split with collection resonance margin note; stacked on narrow containers), never a 3-column SaaS grid or infinite feed.
- **Controls:** Buttons need concrete verbs, `:focus-visible`, `scale(0.985)` press feedback, and `:disabled` (`opacity: 0.45`). High-frequency keyboard/list interactions respond in 0ms; directional transitions use `transform`/`opacity` only and respect `prefers-reduced-motion`.
- **E-Ink (`<html class="eink">`, `eink.css`):** Pure `#FFFFFF` / `#000000` only (no grays/alpha/shadows), 0ms motion, whole-screen paging; covers/illustrations stay color.
