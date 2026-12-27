"""The app's colour tokens (TaxonPages palette), defined once.

Used by the page itself (main.py) and by the stand-alone start-up splash
(`boot_screen.splash_document`), so both draw from the same values. The `dark` class on
<html> switches to the dark set.
"""

CSS = """
      /* Light: no black and no white. Dark grey text on softened surfaces, as dark mode has
         grey surfaces instead of black. */
      :root {
        --tp-primary:           rgb(0,0,0);
        --tp-primary-content:   rgb(255,255,255);
        --tp-secondary:         rgb(3,105,161);
        --tp-danger:            rgb(198,40,40);
        --tp-warning:           rgb(172,78,8);
        --tp-secondary-hover:   #075985;
        --tp-base-background:   rgb(236,239,244);
        --tp-base-foreground:   rgb(248,249,251);
        --tp-base-muted:        rgb(220,226,235);
        /* soft: secondary text that is meant to be READ (titles, hints, place/date lines),
           >=4.5:1 on both light surfaces.
           faint: what is meant to recede (empty-state notes, rank labels, separators, X),
           about 2.5:1. */
        --tp-base-soft:         rgb(98,105,119);
        --tp-base-faint:        rgb(148,155,167);
        --tp-base-lighter:      rgb(55,65,81);
        --tp-base-border:       rgb(196,205,217);
        --tp-base-content:      rgb(55,65,81);
        /* Digitize mode accents (segmented toggle) — all ≥4.5:1 with white text,
           used in BOTH themes so the active segment's label stays readable. */
        --mode-standard:        rgb(3,105,161);   /* sky-700  */
        --mode-mounting:        rgb(180,83,9);    /* amber-800 */
        --mode-visiting:        rgb(15,118,110);  /* teal-700  */
        --mode-observation:     rgb(109,40,217);  /* violet-700 */
      }
      .dark {
        --tp-primary:           rgb(23,23,23);
        --tp-primary-content:   rgb(255,255,255);
        --tp-secondary:         rgb(14,165,233);
        --tp-danger:            rgb(248,113,113);
        --tp-warning:           rgb(245,158,11);
        --tp-secondary-hover:   #0284c7;
        --tp-base-background:   rgb(23,23,23);
        --tp-base-foreground:   rgb(38,38,38);
        --tp-base-muted:        rgb(48,48,48);
        --tp-base-soft:         rgb(200,200,200);
        --tp-base-faint:        rgb(200,200,200);
        --tp-base-lighter:      rgb(220,220,220);
        --tp-base-border:       rgb(55,55,55);
        --tp-base-content:      rgb(255,255,255);
        /* mode accents inherit the deep, white-text-safe :root set (they read
           fine as saturated fills on the dark surface). */
      }
      /* Blue of links and buttons: NiceGUI's own is too pale as text on a light surface.
         It is set on the element itself, hence !important. */
      :root:not(.dark) body:not(.dark) { --q-primary: rgb(42,108,171) !important; }
"""
