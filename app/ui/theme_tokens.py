"""The app's colour tokens (TaxonPages palette), defined once.

Used by the page itself (main.py) and by the stand-alone start-up splash
(`boot_screen.splash_document`), so both draw from the same values. The `dark` class on
<html> switches to the dark set.
"""

CSS = """
      :root {
        --tp-primary:           rgb(0,0,0);
        --tp-primary-content:   rgb(255,255,255);
        --tp-secondary:         rgb(3,105,161);
        --tp-danger:            rgb(198,40,40);
        --tp-warning:           rgb(180,83,9);
        --tp-secondary-hover:   #075985;
        --tp-base-background:   rgb(245,247,251);
        --tp-base-foreground:   rgb(255,255,255);
        --tp-base-muted:        rgb(226,232,240);
        /* soft: secondary text that is meant to be READ (titles, hints, place/date lines),
           TaxonPages' own value, >=4.5:1 on both light surfaces.
           faint: what is meant to recede (empty-state notes, rank labels, separators, X),
           TaxonPages' scrollbar grey, about 2.5:1. */
        --tp-base-soft:         rgb(107,114,128);
        --tp-base-faint:        rgb(156,163,175);
        --tp-base-lighter:      rgb(55,65,81);
        --tp-base-border:       rgb(203,213,225);
        --tp-base-content:      rgb(0,0,0);
        /* Digitize mode accents (segmented toggle) — all ≥4.5:1 with white text,
           used in BOTH themes so the active segment's label stays readable. */
        --mode-standard:        rgb(3,105,161);   /* sky-700  */
        --mode-mounting:        rgb(180,83,9);    /* amber-800 */
        --mode-visiting:        rgb(15,118,110);  /* teal-700  */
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
"""
