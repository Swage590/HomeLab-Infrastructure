# Gemini Style-Locked Prompt Sheet — `expedition-colored-pencil`

All 101 canonical slots (+ Emby library cards template) matching [theme.yaml](./theme.yaml).

---

## Global Style Lock Blocks

Prepend the matching **Prefix** and append the **Negative Rules** to every prompt below so all 101+ images share the exact same hand, paper grain, and color harmony.

### Shared Core Style (`[STYLE]`)
> Hand-drawn fantasy colored-pencil illustration on textured dark charcoal slate paper (`#16191D`), soft layered polychromos wax-pencil shading with visible organic paper tooth and gentle painterly blending, strictly NO hard outlines and NO ink lineart — forms are defined solely by soft tonal values, glowing colored edges, and delicate pencil hatching. Harmonious color palette of deep dark charcoal shadows, lush emerald green (`#3BA87A`), luminous mint-emerald glow (`#5FD49E`), warm burnished gold (`#D8A657`), and subtle muted jewel accents.

### Composition Modifiers by Category
- **`[ICON]` (1:1, `1024×1024`):** Single isolated centered emblem/subject with generous clean margin (~12% padding) against a completely flat, solid, uniform dark charcoal background (`#16191D`) with no border, no frame, and no ground shadow touching the edges. Bold readable silhouette designed to remain clear even when scaled down to 32×32 px.
- **`[BANNER]` (2:1 wide, `1024×512`):** Wide panoramic 2:1 fantasy illustration on dark charcoal paper (`#121518`), with the focal subject framed cleanly and the outer edges fading naturally into deep dark charcoal vignette so it blends seamlessly into a dark terminal.
- **`[BACKDROP]` (16:9, `2560×1440`):** Atmospheric wide 16:9 fantasy illustration on dark charcoal paper with rich environmental detail along the perimeter/lower third and calm, uncluttered low-contrast dark charcoal negative space across the UI overlay zone so floating cards and login forms stay effortlessly legible.
- **`[VIGNETTE]` (1:1, `1024×1024`):** Charming centered fantasy storybook vignette on dark charcoal slate paper (`#16191D`), floating softly with feathered organic edges fading cleanly into the solid dark background.

### Global Negative Rules (`[NEG]`)
> Strictly NO text, NO letters, NO words, NO numbers, NO watermarks, NO signatures, NO hard black outlines, NO comic ink lines, NO glossy 3D CGI rendering, NO neon cyberpunk glare.

---

## Category 0 — Master Homelab Identity (4 Prompts)

| Slot | Ratio | Prompt |
|---|---|---|
| `brand/crest-emblem.png` | 1:1 | `[STYLE] [ICON]` Master expedition crest emblem: a symmetrical four-pointed emerald compass star radiating soft mint-emerald light, gently cradled by warm burnished-gold oak leaves and a crossed subtle quill and slender sword hilt behind the star. `[NEG]` |
| `brand/crest-wide.png` | 3:1 | `[STYLE]` Wide horizontal 3:1 ornamental expedition banner crest centered on a flat solid dark charcoal background (`#16191D`): a glowing emerald compass rose centerpiece flanked symmetrically by flowing golden oak-leaf flourishes and delicate emerald-tipped botanical scrolls. Generous margin, clean silhouette. `[NEG]` |
| `brand/avatar-owner.png` | 1:1 | `[STYLE]` Square fantasy portrait bust on textured dark charcoal paper: a warm, approachable hooded expedition cartographer-mage holding a small glowing emerald glass lantern near their chest, warm golden candlelight grazing the hood and collar, soft misty forest tones behind. `[NEG]` |
| `brand/avatar-default.png` | 1:1 | `[STYLE]` Square fantasy portrait bust on textured dark charcoal paper: a gentle, mysterious cloaked wayfarer in soft emerald-green and charcoal wool holding a glowing golden-tipped wooden travel staff, face softly shaded beneath the hood. `[NEG]` |

---

## Category 1 — Canonical Icons (47 Prompts)

*All 47 use `[STYLE] [ICON] ... [NEG]` at **1:1**.*

### 1A. User-Facing Web Applications (15)
1. **`icons/app-homepage.png`** — An ornate antique burnished-gold wayfinder compass with a glowing emerald crystal needle resting diagonally atop a softly curled dark-parchment expedition map scroll.
2. **`icons/app-authentik.png`** — An intricate gilded fantasy skeleton key wrapped in swirling luminous emerald wisps beside a small brass gatekeeper lantern with a glowing amber-gold flame.
3. **`icons/app-blog.png`** — A lush emerald-and-gold feathered writing quill dipped gracefully into a faceted glass inkwell glowing softly with shimmering emerald ink.
4. **`icons/app-bookstack.png`** — A neat angled stack of three weathered leather-bound fantasy spellbooks with burnished-gold corner clasps and glowing emerald silk bookmarks peeking from the pages.
5. **`icons/app-windmill.png`** — A charming miniature fantasy wooden tower windmill with warm glowing golden windows and gracefully tilted sails sketched with soft glowing emerald light.
6. **`icons/app-photoprism.png`** — A floating faceted crystal prism refracting a delicate warm golden sunbeam into soft drifting dust of emerald, sapphire, amethyst, and rose colored-pencil light.
7. **`icons/app-uptime-kuma.png`** — A gentle, cozy fantasy spirit bear curled peacefully around a softly glowing emerald hearth-orb, warm golden highlights along its fur.
8. **`icons/app-home-assistant.png`** — An enchanted miniature cottage lantern with a mossy curved roof and a warm golden-emerald glow shining softly from its tiny arched window.
9. **`icons/app-emby.png`** — An ornate antique brass bard's magic-lantern projector emitting a soft cone of warm golden and emerald starlight from its curved glass lens.
10. **`icons/app-radarr.png`** — A collapsible burnished-gold brass spyglass crossed gently with an enchanted glowing emerald celestial film-reel ring.
11. **`icons/app-sonarr.png`** — A delicate fantasy brass chime-bell and glowing emerald crystal tuning fork entwined with miniature ribbon scrolls and golden musical sparks.
12. **`icons/app-prowlarr.png`** — A sleek shadowy forest lynx with luminous emerald eyes and softly tufted ears perched poised atop a golden compass-rose medallion.
13. **`icons/app-qbittorrent.png`** — A round corked glass apothecary bottle containing a tiny golden-sailed fantasy courier ship riding luminous swirling emerald waves.
14. **`icons/app-cleanuparr.png`** — A jaunty enchanted wooden wizard's broom bound with golden twine, sweeping a graceful swirl of shimmering emerald and amber stardust.
15. **`icons/app-llm-pool.png`** — A serene mystical fantasy sage llama wearing a delicate burnished-gold forehead circlet, with a softly glowing emerald oracle crystal floating above its brow.

### 1B. Platform & Backend Services (6)
16. **`icons/backend-traefik.png`** — A miniature carved stone twin-arched fantasy portal gate humming softly with glowing emerald directional light streaming through both arches.
17. **`icons/backend-metallb.png`** — Ornate suspended burnished-gold alchemist's balance scales holding two evenly balanced softly glowing emerald orbs.
18. **`icons/backend-flux.png`** — A graceful glowing emerald-and-gold ouroboros ley-line ring flowing smoothly in a continuous loop with delicate golden stardust sparks.
19. **`icons/backend-ceph.png`** — A graceful deep-emerald arcane octopus with softly curled tentacles gently cradling glowing warm-gold crystal shards.
20. **`icons/backend-watchtower.png`** — A slender mossy fantasy stone watchtower crowned by a warm blazing golden-and-emerald signal brazier at its summit.
21. **`icons/backend-k3s.png`** — An antique carved wooden fantasy ship's helm inlaid with burnished gold fittings and a glowing emerald gemstone at its hub.

### 1C. Physical Hardware & Networking (8)
22. **`icons/host-knight.png`** — A noble fantasy Knight's steel-and-gold greathelm topped with a flowing emerald-green plume, paired cleanly with a heater shield bearing a golden compass accent.
23. **`icons/host-warrior.png`** — A rugged fantasy Warrior's fur-trimmed bronze pauldron and a finely forged double-edged battleaxe gleaming with warm gold inlays and soft emerald sheen.
24. **`icons/host-paladin.png`** — A radiant fantasy Paladin's winged sun-crested helm resting before a golden kite shield glowing softly with a warm emerald-and-amber healing aura.
25. **`icons/host-barbarian.png`** — A fierce fantasy Barbarian's leather-wrapped stone-and-gold warhammer resting against a carved antlered totem adorned with emerald beads.
26. **`icons/hw-ha-host.png`** — A sturdy enchanted mossy cottage resting atop a smooth dark hearthstone pedestal illuminated from within by warm golden-emerald light.
27. **`icons/hw-ucg-max.png`** — A grand miniature gilded fantasy castle gatehouse archway crowned by a hovering emerald waystone crystal.
28. **`icons/hw-switch-mini.png`** — A compact silver-and-stone arcane crossroads waystone smoothly splitting five delicate glowing emerald ley-threads.
29. **`icons/hw-switch-16.png`** — An ornate multi-branched brass-and-obsidian arcane ley-line junction stone radiating delicate golden and emerald light channels.

### 1D. VMs, LXCs & Workstations (18)
30. **`icons/host-shadow-knight.png`** — Ethereal shadow-realm echo of the Knight's helm and shield: translucent smoky charcoal-and-amethyst phantom armor glowing gently from within with luminous mint-emerald spirit light and muted silver-gold trim.
31. **`icons/host-shadow-warrior.png`** — Ethereal shadow-realm echo of the Warrior's battleaxe and pauldron: woven from smoky violet-charcoal mist with a glowing mint-emerald phantom blade edge and drifting golden embers.
32. **`icons/host-shadow-paladin.png`** — Ethereal twilight-eclipse echo of the Paladin's crest: a dark burnished-gold crescent moon halo framing a shadowed winged helm glowing softly with cool emerald and pale violet aura.
33. **`icons/host-shadow-barbarian.png`** — Ethereal shadow-realm echo of the Barbarian's warhammer and totem: sculpted from swirling dark smoke and obsidian crackled softly with glowing emerald and amethyst veins.
34. **`icons/host-vault.png`** — A heavy circular obsidian-and-burnished-gold dwarven treasure vault door with intricate concentric geometric spokes glowing softly emerald at the lock core.
35. **`icons/host-hermes.png`** — A burnished-gold winged fantasy messenger helm resting beside a soft leather herald's satchel overflowing with glowing emerald-sealed scrolls.
36. **`icons/host-op-connect.png`** — A cozy tavern locksmith's antique brass keyring holding three ornate keys beside a miniature iron-and-gold strongbox glowing softly at the keyhole.
37. **`icons/host-ipa.png`** — A royal burnished-gold signet ring resting beside a glowing emerald wax seal stamped onto a rolled guild charter.
38. **`icons/host-k3s-lb.png`** — A floating carved obsidian-and-gold bridge keystone gracefully splitting a single beam of luminous emerald light into three equal streams.
39. **`icons/host-postgres.png`** — A noble fantasy armored war-elephant adorned in deep sapphire and burnished-gold caparison, carrying a glowing emerald archive crystal on its back.
40. **`icons/host-mariadb.png`** — A mystical fantasy sea-seal with glossy dark-slate and teal fur coiled gently around a luminous pearl-and-gold scroll.
41. **`icons/host-obsidian-sync.png`** — A floating faceted black obsidian crystal shard gently bound by delicate orbiting threads of glowing amethyst and emerald light.
42. **`icons/host-smtp.png`** — A graceful fantasy barn owl mid-glide with soft warm-ivory and gold-dusted wings, clutching a wax-sealed parchment scroll tied with an emerald ribbon.
43. **`icons/host-smb.png`** — An open warm lantern-lit wooden guild supply chest overflowing gently with rolled maps, glowing emerald crystals, brass instruments, and neatly bound ledgers.
44. **`icons/host-mage.png`** — An ornate leather-bound arcane mage's spellbook hovering slightly open with glowing emerald runes and warm golden sparks rising from its parchment pages.
45. **`icons/host-witch.png`** — A finely cast dark-iron witch's cauldron simmering gently with luminous emerald mist and delicate golden starlight wisps beside a crooked silver-trimmed pointed hat.
46. **`icons/host-wizard.png`** — A carved dark-oak wizard's arcane staff crowned with a floating faceted emerald crystal wrapped in burnished-gold filigree and subtle glowing runes.
47. **`icons/host-ranger.png`** — A recurved dark-yew ranger's hunting bow crossed neatly with two gold-fletched arrows and a small emerald-inlaid brass wayfinder compass.

---

## Category 2 — SSH Logon Splashscreens (22 Prompts)

*All 22 use `[STYLE] [BANNER] ... [NEG]` at **2:1** (`1024×512`).*

1. **`ssh-banners/knight.png`** — A chivalrous fantasy Knight in weathered steel-and-gold armor with a flowing emerald cloak standing sentinel on a misty stone mountain rampart, holding a lantern against dark twilight clouds.
2. **`ssh-banners/warrior.png`** — A seasoned fantasy Warrior resting by a warm glowing iron camp brazier beneath dark pine boughs, burnished-gold battleaxe leaning against a mossy boulder, soft emerald fireflies drifting in the shadows.
3. **`ssh-banners/paladin.png`** — A radiant fantasy Paladin kneeling peacefully beneath ancient gothic stone arches as soft golden light and gentle emerald healing motes descend through the darkness.
4. **`ssh-banners/barbarian.png`** — A mighty fantasy Barbarian standing atop jagged dark mountain peaks, leather cloak billowing in the wind beneath a soft ribbon of emerald and warm-gold aurora.
5. **`ssh-banners/shadow-knight.png`** — Dark shadow-realm mirror of the Knight's rampart: an ethereal smoky-armored phantom Knight standing guard atop a misty astral battlement bathed in luminous mint-emerald and soft amethyst light.
6. **`ssh-banners/shadow-warrior.png`** — Dark shadow-realm mirror of the Warrior's camp: a spectral hooded Warrior seated beside a cool emerald-flamed spirit brazier amid shadowy twilight pines.
7. **`ssh-banners/shadow-paladin.png`** — Dark shadow-realm mirror of the Paladin's sanctuary: a shadowed winged Paladin beneath ruined twilight arches lit by a golden-emerald lunar eclipse.
8. **`ssh-banners/shadow-barbarian.png`** — Dark shadow-realm mirror of the Barbarian's peak: a towering phantom Barbarian silhouette on obsidian crags surrounded by swirling amethyst mist and glowing emerald aurora sparks.
9. **`ssh-banners/vault.png`** — A grand panoramic subterranean dwarven treasure vault hall lined with towering carved obsidian pillars glowing with emerald inlay and rows of gilded iron coffers.
10. **`ssh-banners/ipa.png`** — A majestic candlelit Hall of Guilds hung with long emerald-and-gold tapestries leading toward an illuminated marble dais holding an open royal registry book.
11. **`ssh-banners/hermes.png`** — A winged fantasy herald gliding gracefully above misty midnight castle spires, trailing ribbons of warm golden light and floating sealed scrolls.
12. **`ssh-banners/op-connect.png`** — A cozy, secret candlelit locksmith's study tucked behind a quiet tavern stone wall, rows of gleaming antique brass keys hanging above an ornate iron vault box.
13. **`ssh-banners/k3s-lb.png`** — An ancient moss-draped stone viaduct arching across a dark misty valley as a luminous emerald river splits cleanly into three glowing channels beneath its arches.
14. **`ssh-banners/postgres.png`** — A serene subterranean crystal archive chamber guarded by a monumental carved sapphire-and-gold fantasy elephant beneath hanging warm lanterns.
15. **`ssh-banners/mariadb.png`** — A tranquil lantern-lit subterranean grotto library reflected in glass-still dark water as a luminous mystical sea-seal glides past stone shelves of scrolls.
16. **`ssh-banners/obsidian-sync.png`** — A ring of slender faceted obsidian monoliths floating gently above a dark chasm, linked together by delicate shimmering threads of amethyst and emerald light.
17. **`ssh-banners/smtp.png`** — A midnight stone owlery tower window opening onto a starry sky as two gentle barn owls take flight carrying tiny wax-sealed parchment scrolls.
18. **`ssh-banners/smb.png`** — A warm, cozy timber-framed fantasy guild supply hall glowing with hanging brass lanterns, stacked wooden crates, barrels, rolled tapestries, and neatly cataloged relics.
19. **`ssh-banners/mage.png`** — A serene twilight arcane observatory where a hooded fantasy Mage studies an open floating spellbook beside glowing emerald crystal sconces and enchanted golden magic-lantern reels.
20. **`ssh-banners/witch.png`** — A moody woodland cottage hearth at midnight where a fantasy Witch tends a luminous emerald-misted iron cauldron surrounded by hanging dried herbs, glowing glass vials, and golden fireflies.
21. **`ssh-banners/wizard.png`** — A wayfarer Wizard's quiet cliffside camp desk in twilight featuring a carved emerald-crowned staff leaning beside an open leather grimoire, brass compass, and tiny lantern overlooking a starry horizon.
22. **`ssh-banners/ranger.png`** — A cloaked fantasy Ranger perched quietly on a mossy pine ridge at dusk, yew bow resting across their knee beside a glowing brass pocket lantern under drifting golden stardust.

---

## Category 3 — Web UI Backdrops & Hero Banners (13 Prompts + Emby Library Template)

*All 16:9 (`2560×1440` or `1920×1080`) using `[STYLE] [BACKDROP] ... [NEG]` except `blog-og.png` (`1200×630`).*

1. **`backdrops/homepage-bg.png`** *(16:9)* — Sweeping panoramic twilight vista of the Expedition guild citadel perched on misty forested cliffs along the lower third, warm golden lantern windows glowing gently in the distance, while the upper two-thirds open into a calm, uncluttered dark charcoal starry sky brushed with faint emerald aurora for crisp dashboard card readability.
2. **`backdrops/authentik-login.png`** *(16:9)* — An enchanted mossy stone threshold archway standing on the left third of a dark woodland clearing, softly lit by hanging golden lanterns and glowing emerald fireflies, leaving the center and right side calm, shadowy dark charcoal forest mist so the login card floats cleanly over it.
3. **`backdrops/authentik-recovery.png`** *(16:9)* — A cozy candlelit apothecary and keysmith workbench framing the bottom and left edges with brass keys, glowing emerald glass vials, and rolled parchment, fading into calm dark charcoal wall shadow across the center-right.
4. **`backdrops/authentik-enroll.png`** *(16:9)* — A warm illuminated guild registry hall framed by gothic arches along the sides, an open glowing leather ledger resting at the bottom left, and tranquil dark-paper negative space in the center for onboarding cards.
5. **`backdrops/emby-login.png`** *(16:9)* — A cozy fantasy woodland amphitheater at dusk with softly glowing string lanterns draped between mossy trees and drifting golden fireflies, deep velvet-dark shadows in the center for the login box.
6. **`backdrops/home-assistant-bg.png`** *(16:9)* — A minimalist, atmospheric dark-charcoal sketchbook backdrop with delicate glowing botanical ivy and tiny warm hearth-lantern accents framing only the outer corners, keeping the central 75% very calm, textured dark slate paper for smart-home widget clarity.
7. **`backdrops/proxmox-login.png`** *(16:9)* — A candlelit fantasy war-room oak map table along the lower edge displaying a glowing emerald realm map and four miniature Expedition party banners (Knight, Warrior, Paladin, Barbarian), fading into quiet dark stone chamber shadows above.
8. **`backdrops/freeipa-login.png`** *(16:9)* — A dimly lit royal archive hall with tall deep-emerald tapestries and soft golden wall sconces along the far edges, calm dark charcoal center space for the FreeIPA login form.
9. **`backdrops/bookstack-hero.png`** *(16:9)* — Towering ancient candlelit library bookshelves framing the left and right edges with warm leather spines and floating golden dust motes, receding softly into dark charcoal shadow in the middle.
10. **`backdrops/photoprism-cover.png`** *(16:9)* — A serene dark gallery of softly floating illuminated golden frames and refracted emerald prism-dust drifting through misty twilight air.
11. **`backdrops/uptime-kuma-bg.png`** *(16:9)* — View from a mossy stone watchtower parapet along the bottom foreground looking across a dark misty valley dotted with tiny steadfast glowing emerald signal beacons under a calm starry sky.
12. **`backdrops/blog-hero.png`** *(16:9)* — A fantasy scribe's warm candlelit wooden desk overlooking an arched window onto misty emerald-lit mountain peaks, featuring an open journal, glowing emerald inkwell, and feathered quill on the right third.
13. **`backdrops/blog-og.png`** *(1.91:1, `1200×630`)* — Balanced editorial fantasy vignette on dark charcoal paper: the Expedition emerald compass star, golden feather quill, and misty valley silhouette arranged harmoniously with soft glowing edges.
14. **`backdrops/emby-lib-<name>.png`** *(16:9, `1280×720` — repeat per Emby library)* — `[STYLE]` Cozy 16:9 fantasy poster card on dark charcoal paper depicting `<library subject: e.g., Movies = grand candlelit storybook theater stage; TV Shows = stack of glowing episodic scrolls beside a hearth; Anime = floating emerald paper lanterns over cherry blossoms; Music = glowing gilded lute & harp in firefly mist>`. `[NEG]`

---

## Category 4 — Traefik Custom Error Pages (7 Prompts)

*All 7 use `[STYLE] [VIGNETTE] ... [NEG]` at **1:1** (`1024×1024`).*

1. **`errors/401-unauthorized.png`** — A sleepy, friendly hooded fantasy gatekeeper holding a glowing amber lantern in one hand and raising a gloved hand gently in front of a latched emerald-warded iron gate.
2. **`errors/403-forbidden.png`** — A stoic little carved stone gargoyle perched quietly before a closed oak doorway crisscrossed with softly shimmering golden protective light-threads.
3. **`errors/404-not-found.png`** — A charming bewildered fantasy explorer in an emerald cloak holding a glowing lantern close to a blank, slightly torn parchment map while soft twilight mist swirls around their boots.
4. **`errors/500-internal-error.png`** — A tipped-over glass alchemist's flask on a wooden desk puffing out a comical cloud of shimmering emerald smoke and golden sparks over scattered parchment scrolls.
5. **`errors/502-bad-gateway.png`** — A weathered fantasy rope-and-plank bridge broken neatly in the middle over a misty dark chasm, while an emerald stone portal arch flickers softly on the far cliff.
6. **`errors/503-service-unavailable.png`** — A cozy closed fantasy craftsman's arched oak door with a small hanging wooden lantern and neatly resting hammer and wrench leaning beside the doorstep.
7. **`errors/504-gateway-timeout.png`** — An ornate brass fantasy hourglass whose final grains of glowing emerald sand have come to rest at the bottom, with a tiny drowsy owl snoozing peacefully beside it.

---

## Category 5 — Workstations & Personal Devices (6 Prompts)

*All use `[STYLE] ... [NEG]` with calm negative space in OS clock/icon areas.*

1. **`devices/witch-wallpaper.png`** *(16:9, `3840×2160`)* — Sweeping dark-paper fantasy vista of an ancient twilight grove encircling a witch's lantern-lit stone cottage: towering mossy oaks framing the left and right edges, glowing emerald crystal herbs and soft golden fireflies drifting over a dark woodland clearing.
2. **`devices/witch-lockscreen.png`** *(16:9, `3840×2160`)* — Quiet, dramatic close-up of a rune-carved obsidian sanctuary archway tangled with glowing emerald ivy and delicate golden filigree along the edges, leaving the center calm dark charcoal slate paper for the Hyprlock clock and password prompt.
3. **`devices/wizard-wallpaper.png`** *(16:10, `3840×2400`)* — Moonlit high mountain ridge overlooking the distant softly glowing emerald spires of a wizard's star-tower and the Expedition citadel across a misty valley, framed by dark pine silhouettes on the right.
4. **`devices/wizard-lockscreen.png`** *(16:10, `3840×2400`)* — A single antique brass wizard's lantern hanging gracefully from a carved staff against a dark pine branch in the upper-left corner, casting warm golden and soft emerald light across calm textured charcoal night sky.
5. **`devices/ranger-wallpaper.png`** *(9:19.5 vertical, `1440×3120`)* — Vertical fantasy vista of a slender mossy stone ranger watchtower rising gracefully from mist-filled pine woods in the lower half toward an expansive calm dark charcoal sky dusted with delicate emerald aurora and warm gold stars.
6. **`devices/ranger-lockscreen.png`** *(9:19.5 vertical, `1440×3120`)* — Vertical composition with a ranger's weathered yew bow, glowing brass compass, and small camp lantern resting peacefully in the lower third amid dark forest mist, while the upper half remains uncluttered starry dark charcoal paper for the Android lock clock.

---

## Category 6 — Low-Level Boot Splashscreens (2 Prompts + 1 Auto-Derived)

1. **`boot/grub-splash.png`** *(16:9, `1920×1080`)* — `[STYLE]` Minimalist dark-charcoal fantasy landscape with a softly sketched silhouetted Expedition mountain range and tiny distant glowing emerald beacons hugging only the bottom 25% of the frame, while the upper 75% is ultra-clean, very dark textured charcoal sky (`#121518`) so GRUB2 and Limine boot menu entries remain razor-sharp and legible. `[NEG]`
2. **`boot/plymouth-spinner.png`** *(1:1, `128×128`)* — `[STYLE] [ICON]` A delicate, perfectly circular and radially symmetrical golden-and-emerald arcane compass ring drawn in fine colored-pencil strokes on flat solid `#16191D` charcoal background, hollow open center, clean continuous ring silhouette suitable for smooth 360-degree boot spinner rotation. `[NEG]`
3. **`boot/ovmf-splash.bmp`** *(Auto-derived by `build-and-sync.sh` from `brand/crest-emblem.png` → `800×600` 24-bit uncompressed BMP on `#000000`.)*
