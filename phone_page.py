"""The Delilah app on your phone (served by phone_link.py over your Wi-Fi): Today, Planner, Money, Work and
Shared (clipboard + files), with News one tap from Today and Ask always in the top bar. Light by default;
Dark or Auto in Settings (tap your picture, top left).

Signing in: the QR code carries the phone key after a #. The page swaps it for this phone's own pass and puts
the pass in the page's address (?d=...). Safari keeps it, and "Add to Home Screen" bakes it into the icon, so
the Home Screen app is signed in from the first tap and stays signed in (iOS gives Home Screen apps their own
storage, and may clear a site's storage after a week unused: the address survives both).

The typeface is Outfit (the Hub's), served by the laptop: the page loads nothing from the internet."""

PAGE = r"""<!doctype html>
<html lang="en" data-theme="light"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Delilah">
<meta name="theme-color" id="tc" content="#f6f5fb">
<meta name="referrer" content="no-referrer">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="manifest" id="mf" href="/manifest.json">
<title>Delilah</title>
<script>
addEventListener("resize",function(){var o=innerWidth>innerHeight?1:0;if(o!==vhO){vhO=o;maxVH=0}maxVH=Math.max(maxVH,innerHeight)});
/* iOS Home Screen apps: after the keyboard closes, the page height can stay shrunk, leaving the tab bar floating.
   Remember the tallest height seen and force WebKit to re-measure when we're short of it. */
var maxVH=innerHeight,vhO=innerWidth>innerHeight?1:0;
function healVH(){var a=document.activeElement;if(a&&/^(INPUT|TEXTAREA)$/.test(a.tagName))return;
 if(maxVH-innerHeight<=4)return;var y=scrollY,b=document.body;b.style.display="none";void b.offsetHeight;b.style.display="";scrollTo(0,y);
 setTimeout(function(){if(maxVH-innerHeight>4){document.documentElement.style.height="100.1%";void document.body.offsetHeight;document.documentElement.style.height="";}},60);}
document.addEventListener("focusout",function(e){if(/^(INPUT|TEXTAREA)$/.test(e.target.tagName))setTimeout(healVH,140)});
document.addEventListener("visibilitychange",function(){if(!document.hidden)setTimeout(healVH,200)});
addEventListener("pageshow",function(){setTimeout(healVH,200)});
</script>
<script>(function(){var q=(location.search.match(/[?&]theme=(light|dark|auto)/)||[])[1];if(q)localStorage.setItem("delilah_theme",q);
 var t=localStorage.getItem("delilah_theme")||"light";
 if(t==="auto")t=matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light";document.documentElement.dataset.theme=t})()</script>
<style>
@font-face{font-family:Outfit;font-weight:400;font-display:swap;src:url(/fonts/Outfit-Regular.ttf) format("truetype")}
@font-face{font-family:Outfit;font-weight:500;font-display:swap;src:url(/fonts/Outfit-Medium.ttf) format("truetype")}
@font-face{font-family:Outfit;font-weight:600;font-display:swap;src:url(/fonts/Outfit-SemiBold.ttf) format("truetype")}
@font-face{font-family:Outfit;font-weight:700;font-display:swap;src:url(/fonts/Outfit-Bold.ttf) format("truetype")}
:root{color-scheme:light;
--bg:#f6f5fb;--sbar:linear-gradient(100deg,#5b3be0,#7c5cff);--bar:rgba(246,245,251,.82);--card:#fff;--card2:#f8f7fc;--well:#efedf6;--tint:#f4f1ff;--tint2:#e8e2ff;
--line:#ebe9f2;--line2:#dedbe9;--ink:#17151f;--ink2:#605d72;--ink3:#9b98ac;
--acc:#6d4cf5;--acc2:#5b3ae6;--accs:#efebff;--accink:#5233d9;
--spend:#6d4cf5;--earn:#0e9f8e;--prev:#b9b6c8;
--good:#0f8a5f;--goods:#e3f6ee;--bad:#d92d4b;--bads:#fde8ec;--warn:#b45309;--warns:#fdf0dc;
--sh:0 1px 2px rgba(23,21,31,.04),0 12px 32px -18px rgba(76,52,170,.22);--sh2:0 1px 2px rgba(23,21,31,.06);
--glow:radial-gradient(130% 340px at 50% -60px,#e7e0ff 0%,rgba(246,245,251,0) 75%);
--r:22px;--r2:16px;--tab:64px}
[data-theme=dark]{color-scheme:dark;
--bg:#0c0b13;--sbar:#0c0b13;--bar:rgba(12,11,19,.8);--card:#16151f;--card2:#1b1a26;--well:#201f2d;--tint:#1d1934;--tint2:#2b2552;
--line:#262435;--line2:#33314a;--ink:#f2f0fa;--ink2:#a9a5be;--ink3:#706c89;
--acc:#8b74ff;--acc2:#9d8aff;--accs:#252046;--accink:#b6a8ff;
--spend:#8b74ff;--earn:#10a596;--prev:#4b4865;
--good:#34d399;--goods:#10291f;--bad:#fb7185;--bads:#33141c;--warn:#fbbf24;--warns:#2e2410;
--sh:0 1px 0 rgba(255,255,255,.02) inset;--sh2:none;
--glow:radial-gradient(130% 340px at 50% -60px,#231d48 0%,rgba(12,11,19,0) 75%)}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;min-height:100%;background:var(--bg);color:var(--ink);
font:400 15px/1.45 Outfit,-apple-system,BlinkMacSystemFont,system-ui,sans-serif;-webkit-font-smoothing:antialiased;
font-feature-settings:"tnum" 0}
body{background:var(--glow),var(--bg);background-repeat:no-repeat}
/* Home Screen app: the status bar is see-through with white text, so give the strip behind the clock a colour it reads on */
@media (display-mode: standalone){body::before{content:"";position:fixed;top:0;left:0;right:0;height:env(safe-area-inset-top);z-index:60;background:var(--sbar);pointer-events:none}}
button{font:inherit;color:inherit;border:0;background:none;cursor:pointer;padding:0}
a{color:inherit;text-decoration:none}
input,textarea{font:inherit}
.num{font-variant-numeric:tabular-nums}

/* top bar */
.bar{position:sticky;top:0;z-index:25;display:flex;align-items:center;justify-content:space-between;
padding:calc(env(safe-area-inset-top) + 8px) 18px 8px;background:var(--bar);backdrop-filter:saturate(180%) blur(18px);-webkit-backdrop-filter:saturate(180%) blur(18px)}
.bar .av{width:38px;height:38px;border-radius:50%;overflow:hidden;box-shadow:0 0 0 1px var(--line2)}
.bar .av img{width:100%;height:100%;display:block}
.bar .ws{display:flex;align-items:center;gap:7px;font-weight:600;font-size:16px;letter-spacing:-.01em}
.live{width:7px;height:7px;border-radius:50%;background:var(--good);box-shadow:0 0 0 3px var(--goods)}
.live.off{background:var(--bad);box-shadow:0 0 0 3px var(--bads)}
.round{width:40px;height:40px;border-radius:50%;background:var(--acc);color:#fff;display:grid;place-items:center;box-shadow:0 8px 18px -8px var(--acc)}
.round svg{width:19px;height:19px}

.view{display:none;padding:6px 18px calc(var(--tab) + env(safe-area-inset-bottom) + 28px)}
.view.on{display:block;animation:fade .25s ease}
@keyframes fade{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:none}}
h1{font-size:31px;line-height:1.12;margin:10px 0 0;font-weight:600;letter-spacing:-.025em}
.lede{color:var(--ink2);font-size:15px;margin:6px 0 0}
.eyebrow{font-size:13px;font-weight:500;color:var(--acc);letter-spacing:.01em;margin-top:10px}
.eyebrow+h1{margin-top:2px}
.sec{display:flex;align-items:baseline;justify-content:space-between;margin:26px 2px 12px}
.sec h2{font-size:19px;font-weight:600;margin:0;letter-spacing:-.015em}
.more{color:var(--acc);font-size:14px;font-weight:500}

/* chips */
.chips{display:flex;gap:8px;overflow-x:auto;margin:18px -18px 0;padding:0 18px 2px;scrollbar-width:none}
.chips::-webkit-scrollbar{display:none}
.chip{flex:none;display:flex;align-items:center;gap:7px;height:38px;padding:0 15px;border-radius:999px;border:1px solid var(--line2);
background:var(--card);font-size:14px;font-weight:500;color:var(--ink);box-shadow:var(--sh2)}
.chip svg{width:16px;height:16px;color:var(--acc)}
.chip.pri{background:var(--acc);border-color:var(--acc);color:#fff;box-shadow:0 8px 18px -10px var(--acc)}
.chip.pri svg{color:#fff}
.chip.on{background:var(--accs);border-color:transparent;color:var(--accink)}

/* cards */
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:16px;box-shadow:var(--sh)}
.card+.card{margin-top:12px}
.card h3{font-size:16px;font-weight:600;margin:0;letter-spacing:-.01em}
.card .ch{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:10px}
.card .ch small{color:var(--ink3);font-size:13px}
.feature{background:linear-gradient(160deg,var(--tint) 0%,var(--card) 115%);border:1px solid var(--tint2);border-radius:var(--r);padding:16px;position:relative;box-shadow:var(--sh)}
.tag{display:inline-flex;align-items:center;gap:6px;height:28px;padding:0 11px;border-radius:999px;border:1px solid var(--tint2);background:var(--card);
color:var(--accink);font-size:12.5px;font-weight:500}
.tag svg{width:13px;height:13px}
.feature .t{font-size:20px;font-weight:600;letter-spacing:-.015em;margin:14px 0 2px;line-height:1.25}
.feature .s{color:var(--ink2);font-size:14px}
.feature .go{position:absolute;top:14px;right:14px;width:34px;height:34px;border-radius:50%;background:var(--card);border:1px solid var(--line);display:grid;place-items:center;color:var(--ink2)}
.feature .go svg{width:16px;height:16px}
.inner{background:var(--card);border:1px solid var(--line);border-radius:14px;margin-top:14px;display:grid;grid-template-columns:repeat(3,1fr)}
.inner div{padding:11px 12px}.inner div+div{border-left:1px solid var(--line)}
.inner b{display:block;font-size:19px;font-weight:600;letter-spacing:-.01em}
.inner span{color:var(--ink3);font-size:12.5px}
.inner .warn b{color:var(--bad)}

.duo{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.mini{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:14px;display:flex;flex-direction:column;min-width:0;box-shadow:var(--sh)}
.sq{--t:#6d4cf5;width:38px;height:38px;border-radius:12px;display:grid;place-items:center;flex:none;
background:color-mix(in srgb,var(--t) 13%,var(--card));color:color-mix(in srgb,var(--t) 88%,var(--ink))}
.sq svg{width:18px;height:18px}
.c-violet{--t:#6d4cf5}.c-sky{--t:#0284c7}.c-green{--t:#0e9f6e}.c-amber{--t:#d97706}.c-rose{--t:#e11d48}.c-peach{--t:#ea580c}.c-slate{--t:#64748b}
[data-theme=dark] .c-violet{--t:#9d8aff}[data-theme=dark] .c-sky{--t:#38bdf8}[data-theme=dark] .c-green{--t:#34d399}[data-theme=dark] .c-amber{--t:#fbbf24}[data-theme=dark] .c-rose{--t:#fb7185}[data-theme=dark] .c-peach{--t:#fb923c}
.mini .lab{font-size:14px;font-weight:500;margin-top:12px;color:var(--ink2)}
.mini .val{font-size:22px;font-weight:600;letter-spacing:-.02em;margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mini .dl{font-size:12.5px;margin-top:2px;color:var(--ink3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mini .spark{height:38px;margin:10px 0 12px}
.mini .spark svg{width:100%;height:100%;display:block;overflow:visible}
.open{margin-top:auto;display:flex;align-items:center;justify-content:space-between;height:38px;padding:0 4px 0 14px;border-radius:999px;background:var(--well);font-size:13.5px;font-weight:500}
.open i{width:30px;height:30px;border-radius:50%;background:var(--acc);display:grid;place-items:center;color:#fff}
.open i svg{width:14px;height:14px;stroke-width:2.4}
.up{color:var(--bad)}.down{color:var(--good)}

/* tiles (one card per row) */
.tiles{display:flex;flex-direction:column;gap:10px}
.tile{display:flex;align-items:center;gap:12px;background:var(--card);border:1px solid var(--line);border-radius:var(--r2);padding:12px 14px;box-shadow:var(--sh2);min-width:0}
.tile .m{flex:1;min-width:0}
.tile .t{font-weight:500;font-size:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tile .d{color:var(--ink3);font-size:13px;margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tile .r{color:var(--ink2);font-size:13px;flex:none;text-align:right}
/* rows inside one card */
.rows .row{display:flex;align-items:center;gap:12px;padding:11px 0;border-top:1px solid var(--line);min-width:0}
.rows .row:first-child{border-top:0;padding-top:2px}
.rows .row:last-child{padding-bottom:2px}
.row .m{flex:1;min-width:0}
.row .t{font-weight:500;font-size:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .d{color:var(--ink3);font-size:13px;margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .r{flex:none;text-align:right;font-size:14px;font-weight:500}
.row .r small{display:block;color:var(--ink3);font-size:12px;font-weight:400}
.amt-in{color:var(--good)}

.chk{width:24px;height:24px;border-radius:50%;border:2px solid var(--line2);flex:none;display:grid;place-items:center;transition:.2s}
.chk.pu{border-color:var(--bad)}.chk.ph{border-color:#f59e0b}
.chk.done{background:var(--good);border-color:var(--good)}
.done-row{opacity:.45;text-decoration:line-through}
.pill{font-size:11.5px;font-weight:500;height:24px;padding:0 9px;border-radius:999px;white-space:nowrap;display:inline-flex;align-items:center;flex:none}
.p-urgent{background:var(--bads);color:var(--bad)}.p-high{background:var(--warns);color:var(--warn)}.p-normal,.p-low{display:none}
.late{color:var(--bad)!important}

/* segmented */
.seg{display:flex;background:var(--well);border-radius:999px;padding:4px;margin:18px 0 14px}
.seg button{flex:1;height:34px;border-radius:999px;font-size:14px;font-weight:500;color:var(--ink2);transition:background .2s}
.seg button.on{background:var(--card);color:var(--ink);box-shadow:0 1px 3px rgba(23,21,31,.1)}
[data-theme=dark] .seg button.on{background:#2c2a3e}
.field{display:flex;gap:8px;align-items:center;background:var(--card);border:1px solid var(--line2);border-radius:999px;padding:5px 5px 5px 18px;margin-bottom:14px;box-shadow:var(--sh2)}
.field input,.field textarea{flex:1;min-width:0;color:var(--ink);background:none;border:0;outline:none;font-size:16px;padding:8px 0;resize:none}
.field input::placeholder,.field textarea::placeholder{color:var(--ink3)}
.field:focus-within{border-color:var(--acc);box-shadow:0 0 0 4px var(--accs)}
.field.tall{border-radius:22px;align-items:flex-end}
.field textarea{max-height:140px}
.send{width:40px;height:40px;border-radius:50%;background:var(--acc);display:grid;place-items:center;flex:none;color:#fff}
.send svg{width:18px;height:18px}
.btn{background:var(--acc);color:#fff;font-weight:500;border-radius:999px;height:40px;padding:0 18px;font-size:15px;flex:none}
.btn.big{width:100%;height:50px;display:flex;align-items:center;justify-content:center;gap:9px;font-size:16px}
.btn.big svg{width:19px;height:19px}
.btn.ghost{background:var(--card);border:1px solid var(--line2);color:var(--ink)}
.btn.sm{height:32px;padding:0 13px;font-size:13.5px;display:inline-flex;align-items:center}
.x{width:32px;height:32px;border-radius:50%;display:grid;place-items:center;color:var(--ink3);flex:none}
.x svg{width:15px;height:15px}

/* charts */
.chart{position:relative;user-select:none;-webkit-user-select:none;touch-action:pan-y}
.chart svg{display:block;width:100%;height:auto;overflow:visible}
.chart text{font:500 11px Outfit,system-ui,sans-serif;fill:var(--ink3)}
.gl{stroke:var(--line);stroke-width:1}
.tip{position:absolute;top:0;pointer-events:none;background:var(--ink);color:var(--bg);border-radius:12px;padding:8px 11px;font-size:12.5px;line-height:1.45;
white-space:nowrap;opacity:0;transition:opacity .12s;z-index:3;box-shadow:0 10px 24px -10px rgba(0,0,0,.4)}
.tip.on{opacity:1}
.tip b{font-weight:600}
.tip i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;vertical-align:0}
.tip i.dash{border-radius:1px;height:2px;width:10px;vertical-align:3px}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:13px;color:var(--ink2);margin-top:10px}
.legend span{display:inline-flex;align-items:center;gap:7px}
.legend i{width:9px;height:9px;border-radius:50%;flex:none}
.legend i.dash{border-radius:1px;height:0;border-top:2px dashed var(--prev);width:14px;background:none!important}
.legend b{color:var(--ink);font-weight:600}
.big{font-size:34px;font-weight:600;letter-spacing:-.03em;line-height:1.1}
.delta{display:inline-flex;align-items:center;gap:4px;height:26px;padding:0 10px;border-radius:999px;font-size:12.5px;font-weight:500}
.delta svg{width:12px;height:12px;stroke-width:2.6}
.delta.up{background:var(--bads);color:var(--bad)}.delta.down{background:var(--goods);color:var(--good)}.delta.flat{background:var(--well);color:var(--ink2)}
.split{display:flex;height:10px;border-radius:6px;overflow:hidden;gap:2px;margin:12px 0 2px}
.split i{display:block;height:100%}
.split i:first-child{border-radius:6px 0 0 6px}.split i:last-child{border-radius:0 6px 6px 0}
.hbar{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 10px;padding:8px 0}
.hbar .n{font-size:14px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:flex;align-items:center;gap:8px}
.hbar .n i{width:8px;height:8px;border-radius:50%;flex:none}
.hbar .v{font-size:14px;font-weight:500;text-align:right}
.hbar .v small{color:var(--ink3);font-weight:400;margin-left:6px}
.hbar .tr{grid-column:1/-1;height:6px;border-radius:4px;background:var(--well);overflow:hidden}
.hbar .tr i{display:block;height:100%;border-radius:4px}
.hbar .tr i.over{background:var(--bad)!important}
.donutwrap{display:flex;align-items:center;gap:16px}
.donutwrap .chart{flex:none;width:128px}
.donutwrap .legend{flex-direction:column;gap:8px;margin:0;flex:1;min-width:0}
.donutwrap .legend span{justify-content:space-between;gap:8px;width:100%}
.donutwrap .legend em{font-style:normal;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ringrow{display:flex;align-items:center;gap:18px}
.ringrow .chart{flex:none;width:112px}
.ringrow .m{flex:1;min-width:0}

/* money hero */
.wallet{border-radius:var(--r);padding:18px;color:#fff;position:relative;overflow:hidden;
background:radial-gradient(120% 140% at 100% 0%,#9b85ff 0%,rgba(155,133,255,0) 55%),linear-gradient(150deg,#6d4cf5 0%,#4b2fd0 100%);box-shadow:0 18px 36px -18px rgba(91,58,230,.7)}
.wallet .l{display:flex;align-items:center;justify-content:space-between;font-size:14px;opacity:.85}
.wallet .eye{width:34px;height:34px;border-radius:50%;background:rgba(255,255,255,.16);display:grid;place-items:center;color:#fff}
.wallet .eye svg{width:17px;height:17px}
.wallet .b{font-size:36px;font-weight:600;letter-spacing:-.03em;margin:2px 0 16px}
.wallet .row2{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.wallet .row2 div{background:rgba(255,255,255,.12);border-radius:14px;padding:10px 12px}
.wallet .row2 span{font-size:12.5px;opacity:.8;display:flex;align-items:center;gap:5px}
.wallet .row2 b{display:block;font-size:17px;font-weight:600;margin-top:1px}
.wallet .row2 svg{width:13px;height:13px;stroke-width:2.4}

/* news */
.story{display:block;padding:14px 0;border-top:1px solid var(--line)}
.story:first-child{border-top:0;padding-top:2px}.story:last-child{padding-bottom:2px}
.story .k{font-size:12px;font-weight:600;display:flex;align-items:center;gap:6px;letter-spacing:.01em}
.story .k:before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
.story .h{font-weight:600;font-size:16px;line-height:1.3;margin:6px 0 4px;letter-spacing:-.01em}
.story .p{color:var(--ink2);font-size:14px;line-height:1.45;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.story .mm{color:var(--ink3);font-size:12.5px;margin-top:6px}
.recap{font-size:14.5px;line-height:1.55;color:var(--ink2);white-space:pre-wrap}
.prog{height:4px;background:var(--well);border-radius:2px;overflow:hidden;margin-top:7px}
.prog i{display:block;height:100%;background:var(--acc);width:0;transition:width .2s}
.empty{color:var(--ink3);font-size:14px;padding:4px 0}
.sk{height:12px;border-radius:6px;background:linear-gradient(90deg,var(--well),var(--card2),var(--well));background-size:200% 100%;animation:sh 1.2s infinite;margin:10px 0}
@keyframes sh{to{background-position:-200% 0}}
.hide{display:none!important}

/* tab bar */
nav.tabs{position:fixed;left:0;right:0;bottom:0;z-index:20;display:flex;padding:6px 8px calc(6px + env(safe-area-inset-bottom));
background:var(--bar);backdrop-filter:saturate(180%) blur(20px);-webkit-backdrop-filter:saturate(180%) blur(20px);border-top:1px solid var(--line)}
nav.tabs::after{content:"";position:absolute;left:0;right:0;top:100%;height:120px;background:var(--bar);backdrop-filter:inherit;-webkit-backdrop-filter:inherit}
nav.tabs button{flex:1;display:flex;flex-direction:column;align-items:center;gap:3px;padding:2px 0;font-size:11px;font-weight:500;color:var(--ink3);position:relative}
nav.tabs button svg{width:23px;height:23px;stroke-width:1.8;padding:3px 12px;box-sizing:content-box;border-radius:999px;transition:background .2s}
nav.tabs button.on{color:var(--accink)}
nav.tabs button.on svg{background:var(--accs)}
nav.tabs .badge{position:absolute;top:0;left:calc(50% + 9px);background:var(--bad);color:#fff;font-size:10px;font-weight:600;
border-radius:8px;padding:0 4px;line-height:16px;min-width:16px;text-align:center;box-shadow:0 0 0 2px var(--bg)}

/* sheets */
.sheet{position:fixed;top:0;left:0;right:0;bottom:0;z-index:40;background:rgba(18,14,36,.35);display:none;backdrop-filter:blur(3px);-webkit-backdrop-filter:blur(3px)}
.sheet.on{display:block}
.panel{position:absolute;left:0;right:0;bottom:0;top:calc(env(safe-area-inset-top) + 28px);background:var(--bg);
border-radius:26px 26px 0 0;display:flex;flex-direction:column;animation:up .28s cubic-bezier(.2,.8,.2,1);box-shadow:0 -10px 40px -20px rgba(0,0,0,.3)}
@keyframes up{from{transform:translateY(50px);opacity:.4}to{transform:none;opacity:1}}
.grab{width:38px;height:5px;border-radius:3px;background:var(--line2);margin:9px auto 4px}
.ph{display:flex;align-items:center;justify-content:space-between;padding:8px 18px 12px}
.ph h2{margin:0;font-size:20px;font-weight:600;letter-spacing:-.015em}
#log{flex:1;overflow-y:auto;padding:6px 16px 14px;display:flex;flex-direction:column;gap:10px}
.msg{max-width:85%;padding:10px 14px;border-radius:20px;white-space:pre-wrap;word-wrap:break-word;font-size:15.5px;line-height:1.45}
.msg.u{align-self:flex-end;background:var(--acc);color:#fff;border-bottom-right-radius:6px}
.msg.h{align-self:flex-start;background:var(--card);border:1px solid var(--line);border-bottom-left-radius:6px;box-shadow:var(--sh2)}
.msg.n{align-self:center;color:var(--ink3);font-size:13px;text-align:center;background:none}
.sheet .chips{margin:0;padding:0 16px 10px}
.ask{padding:8px 14px calc(10px + env(safe-area-inset-bottom))}
.ask .field{margin:0}
.tg{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--ink2);padding:0 20px 8px}
.set{padding:4px 18px 22px;display:flex;flex-direction:column;gap:12px;overflow-y:auto}
.set .lbl{font-size:13px;font-weight:500;color:var(--ink3);margin:6px 4px -4px}
.set .seg{margin:0}
.status{display:flex;align-items:center;gap:12px;background:var(--card);border:1px solid var(--line);border-radius:var(--r2);padding:14px}
.status .sub{color:var(--ink3);font-size:13px}
.switch{display:flex;align-items:center;justify-content:space-between;background:var(--card);border:1px solid var(--line);border-radius:var(--r2);padding:12px 14px;font-size:15px}
.switch input{appearance:none;-webkit-appearance:none;width:46px;height:28px;border-radius:999px;background:var(--line2);position:relative;transition:.2s;margin:0;flex:none}
.switch input:before{content:"";position:absolute;top:3px;left:3px;width:22px;height:22px;border-radius:50%;background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.2);transition:.2s}
.switch input:checked{background:var(--acc)}.switch input:checked:before{left:21px}

/* sign-in gate */
#gate{display:none;padding:calc(env(safe-area-inset-top) + 70px) 26px 40px;text-align:center}
#gate img{width:76px;height:76px;border-radius:50%;margin-bottom:20px;box-shadow:0 14px 34px -12px rgba(109,76,245,.6)}
#gate h1{font-size:27px;margin:0}
#gate p{color:var(--ink2);line-height:1.5;font-size:15px;max-width:330px;margin:10px auto 0}
.codeform{display:flex;gap:8px;max-width:340px;margin:24px auto 0;background:var(--card);border:1px solid var(--line2);border-radius:999px;padding:5px;box-shadow:var(--sh)}
.codeform:focus-within{border-color:var(--acc);box-shadow:0 0 0 4px var(--accs)}
.codeform input{flex:1;min-width:0;font:600 21px/1 Outfit,ui-monospace,monospace;letter-spacing:5px;text-align:center;color:var(--ink);background:none;border:0;outline:none;padding:8px}
.codeform input::placeholder{font:400 15px/1 Outfit,system-ui,sans-serif;letter-spacing:0;color:var(--ink3)}
.or{display:flex;align-items:center;gap:12px;color:var(--ink3);font-size:13px;max-width:340px;margin:16px auto}
.or:before,.or:after{content:"";flex:1;height:1px;background:var(--line2)}
#gate .btn.big{max-width:340px;margin:0 auto}
.set .codeform{margin:0;max-width:none;box-shadow:none}.set .or{margin:0;max-width:none}
.scanmsg{color:var(--ink2);font-size:13.5px;min-height:20px;margin-top:10px}
.scanmsg.bad{color:var(--bad)}.scanmsg.ok{color:var(--good)}
.offline{position:fixed;left:14px;right:14px;top:calc(env(safe-area-inset-top) + 60px);z-index:30;display:none;align-items:center;gap:10px;
background:var(--ink);color:var(--bg);border-radius:16px;padding:11px 14px;font-size:14px;box-shadow:0 14px 30px -14px rgba(0,0,0,.5)}
.offline.on{display:flex}.offline span{flex:1}.offline button{color:var(--acc2);font-weight:600}

/* clipboard */
.chipset{display:flex;gap:6px;overflow-x:auto;margin:0 -18px 14px;padding:0 18px;scrollbar-width:none}
.chipset::-webkit-scrollbar{display:none}
.chipset button{flex:none;height:32px;padding:0 13px;border-radius:999px;font-size:13.5px;font-weight:500;color:var(--ink2);background:var(--card);border:1px solid var(--line)}
.chipset button.on{background:var(--ink);border-color:var(--ink);color:var(--bg)}
.clip{display:flex;gap:12px;align-items:flex-start;background:var(--card);border:1px solid var(--line);border-radius:var(--r2);padding:13px 12px 10px 14px;box-shadow:var(--sh2)}
.clip .m{flex:1;min-width:0}
.clip .t{font-size:15px;line-height:1.4;word-break:break-word;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.clip .t.code{font:13px/1.45 ui-monospace,Menlo,monospace}
.clip .t.url{color:var(--accink)}
.clip .d{color:var(--ink3);font-size:12.5px;margin-top:6px;display:flex;align-items:center;gap:4px;min-width:0}
.clip .d .info{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:flex;align-items:center;gap:5px}
.clip .d .info svg{width:12px;height:12px;flex:none}
.clip .d .mb{flex:none;width:28px;height:24px;display:grid;place-items:center;color:var(--ink3);border-radius:8px}
.clip .d .mb svg{width:15px;height:15px}
.clip .d .mb.on{color:#d97706}
.iconbtn{width:38px;height:38px;border-radius:12px;display:grid;place-items:center;background:var(--well);color:var(--ink2);flex:none}
.iconbtn svg{width:17px;height:17px}
.iconbtn.ok{background:var(--goods);color:var(--good)}
svg{width:20px;height:20px;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.chart svg,.spark svg{stroke:none}
</style></head>
<body>
<div id="gate"><img src="/icon.png" alt=""><h1 id="gh">Connect to Delilah</h1>
<p id="gt">On the laptop open the Hub, then <b>Settings › Your Phone</b>. Type the code shown there, or scan the QR code.</p>
<form class="codeform" id="codeform"><input id="code" inputmode="numeric" autocomplete="one-time-code" maxlength="7" placeholder="6-digit code"><button class="btn">Connect</button></form>
<div class="or">or</div>
<button class="btn big ghost" id="scan"><svg viewBox="0 0 24 24"><path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/></svg>Scan the QR code</button>
<div class="scanmsg" id="scanmsg">The code is in Hub › Settings › Your Phone on the laptop. It changes every 10 minutes.</div>
<button class="more" id="retry" style="margin-top:14px" hidden>Try again</button></div>
<input type="file" id="scanpick" accept="image/*" capture="environment" hidden>
<div class="offline" id="offline"><span>Can’t reach the laptop. Same Wi-Fi, Delilah running?</span><button id="offretry">Retry</button></div>

<div id="app">
<header class="bar"><button class="av" id="meicon" aria-label="Settings"><img src="/icon.png" alt=""></button>
  <div class="ws">Delilah <i class="live" id="live"></i></div>
  <button class="round" id="askbtn" aria-label="Ask Delilah"><svg viewBox="0 0 24 24"><path d="M12 3l1.8 4.6L18 9.4l-4.2 1.8L12 16l-1.8-4.8L6 9.4l4.2-1.8z"/><path d="M19 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/></svg></button></header>

<section class="view on" id="v-today">
  <h1 id="t-hello">Hello</h1>
  <p class="lede" id="t-date"></p>
  <div class="chips" id="t-quick">
    <button class="chip pri" data-q="What's on my schedule today?"><svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="17" rx="3"/><path d="M8 2v4M16 2v4M3 10h18"/></svg>My day</button>
    <button class="chip" data-q="Any important emails?"><svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/></svg>Emails</button>
    <button class="chip" data-q="Focus mode"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/></svg>Focus</button>
    <button class="chip" data-q="What's the weather?"><svg viewBox="0 0 24 24"><path d="M7 18a4 4 0 0 1 0-8 6 6 0 0 1 11.5 2A3.5 3.5 0 0 1 18 18z"/></svg>Weather</button></div>
  <div class="sec"><h2>Up next</h2></div>
  <div id="t-next"></div>
  <div class="sec"><h2>At a glance</h2></div>
  <div class="duo" id="t-duo"></div>
  <div class="sec"><h2>Tasks</h2><a class="more" onclick="show('planner')">See all</a></div>
  <div class="tiles" id="t-tasks"></div>
  <div class="sec"><h2>Top story</h2><a class="more" onclick="show('news')">All news</a></div>
  <div class="card" id="t-news"></div>
</section>

<section class="view" id="v-planner">
  <div class="eyebrow">Planner</div><h1>Your plan</h1><p class="lede" id="p-sub"></p>
  <div class="seg" id="p-seg"><button data-k="tasks" class="on">Tasks</button><button data-k="cal">Calendar</button><button data-k="rem">Reminders</button></div>
  <form class="field" id="p-add"><input id="p-new" placeholder="Add a task, e.g. call Ada at 3pm" enterkeyhint="done"><button class="send" aria-label="Add"><svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg></button></form>
  <div id="p-list"></div>
</section>

<section class="view" id="v-money">
  <div class="eyebrow">Money</div><h1 id="m-h">This month</h1><p class="lede" id="m-sub"></p>
  <div style="height:18px"></div>
  <div class="wallet" id="m-wallet"></div>
  <div class="sec"><h2>Spending</h2><small class="lede" style="margin:0;font-size:13px" id="m-pace"></small></div>
  <div class="card" id="m-trend"></div>
  <div class="sec"><h2>Where it went</h2></div>
  <div class="card" id="m-cats"></div>
  <div id="m-budgets-wrap"><div class="sec"><h2>Budgets</h2></div><div class="card" id="m-budgets"></div></div>
  <div class="sec"><h2>Last 6 months</h2></div>
  <div class="card" id="m-months"></div>
  <div class="sec"><h2>Recent</h2></div>
  <div class="card rows" id="m-recent"></div>
  <div id="m-subs-wrap"><div class="sec"><h2>Coming up</h2></div><div class="tiles" id="m-subs"></div></div>
  <div id="m-goals-wrap"><div class="sec"><h2>Goals</h2></div><div class="card" id="m-goals"></div></div>
  <div class="sec"><h2>Accounts</h2></div>
  <div class="card rows" id="m-accts"></div>
</section>

<section class="view" id="v-work">
  <div class="eyebrow">Work analytics</div><h1 id="w-h">Today</h1><p class="lede">Time at the laptop, by what you were doing</p>
  <div class="seg" id="w-seg"><button data-k="today" class="on">Today</button><button data-k="week">This week</button></div>
  <div class="card" id="w-hero"></div>
  <div class="sec"><h2 id="w-th">Through the day</h2></div>
  <div class="card" id="w-time"></div>
  <div class="sec"><h2>By activity</h2></div>
  <div class="card" id="w-acts"></div>
  <div class="sec"><h2>Windows and pages</h2></div>
  <div class="card rows" id="w-top"></div>
</section>

<section class="view" id="v-news">
  <div class="eyebrow">News</div><h1>Headlines</h1><p class="lede" id="n-sub"></p>
  <div class="seg" id="n-seg"><button data-k="local" class="on">Local</button><button data-k="global">World</button></div>
  <div class="card" id="n-recap" hidden></div>
  <div class="sec" id="n-sec"><h2>Stories</h2></div>
  <div class="card" id="n-list"></div>
</section>

<section class="view" id="v-files">
  <div class="eyebrow">Shared</div><h1 id="s-h">Clipboard</h1><p class="lede" id="s-sub">Copied on the laptop or this phone, newest first</p>
  <div class="seg" id="s-seg"><button data-k="clip" class="on">Clipboard</button><button data-k="files">Files</button></div>
  <div id="s-clip">
    <form class="field tall" id="c-form"><textarea id="c-new" rows="1" placeholder="Paste here to send to the laptop…"></textarea><button class="send" aria-label="Send"><svg viewBox="0 0 24 24"><path d="M4 12l16-8-6 16-2-7z"/></svg></button></form>
    <div class="field" style="padding-left:16px"><svg viewBox="0 0 24 24" style="width:17px;height:17px;color:var(--ink3);flex:none"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg><input id="c-q" type="search" placeholder="Search clipboard" autocomplete="off"></div>
    <div class="chipset" id="c-kinds"><button data-k="" class="on">All</button><button data-k="pinned">Pinned</button><button data-k="url">Links</button><button data-k="code">Code</button><button data-k="money">Money</button></div>
    <div class="tiles" id="c-list"></div>
  </div>
  <div id="s-files" hidden>
    <div class="feature"><div class="sq c-violet"><svg viewBox="0 0 24 24"><path d="M12 16V4M6 10l6-6 6 6M4 20h16"/></svg></div>
      <div class="t" style="margin-top:12px">Send to the laptop</div><div class="s">Photos, videos and documents land in Downloads › From Phone.</div>
      <input type="file" id="pick" multiple hidden>
      <button class="btn big" id="pickbtn" style="margin-top:14px">Choose photos or files</button>
      <div class="rows" id="up" style="margin-top:6px"></div></div>
    <div class="sec"><h2>From the laptop</h2><small class="lede" style="margin:0;font-size:13px" id="f-inn"></small></div>
    <div class="card rows" id="f-in"></div>
    <div class="sec"><h2>Sent to the laptop</h2></div>
    <div class="card rows" id="f-out"></div>
  </div>
</section>
</div>

<nav class="tabs" id="tabs">
  <button data-v="today" class="on"><svg viewBox="0 0 24 24"><path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z"/></svg>Today</button>
  <button data-v="planner"><svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="17" rx="3"/><path d="M8 2v4M16 2v4M3 10h18"/></svg>Planner<span class="badge" id="b-planner" hidden></span></button>
  <button data-v="money"><svg viewBox="0 0 24 24"><path d="M19 7V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-3"/><path d="M21 8h-5a4 4 0 0 0 0 8h5z"/><circle cx="16" cy="12" r=".6"/></svg>Money</button>
  <button data-v="work"><svg viewBox="0 0 24 24"><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/></svg>Work</button>
  <button data-v="files"><svg viewBox="0 0 24 24"><rect x="8" y="3" width="8" height="4" rx="1.5"/><path d="M16 5h1a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h1"/></svg>Shared<span class="badge" id="b-files" hidden></span></button>
</nav>

<div class="sheet" id="sheet"><div class="panel">
  <div class="grab"></div>
  <div class="ph"><h2>Ask Delilah</h2><button class="more" id="close">Done</button></div>
  <div id="log"></div>
  <div class="chips" id="chips">
    <button class="chip" data-q="What's on my schedule today?">My day</button><button class="chip" data-q="Any important emails?">Emails</button>
    <button class="chip" data-q="How much did I spend this month?">Spending</button><button class="chip" data-q="What's the weather?">Weather</button>
    <button class="chip" data-q="How much did I work today?">Work today</button></div>
  <label class="tg"><input type="checkbox" id="speak"> Read answers aloud on the phone</label>
  <form class="ask" id="f"><div class="field"><input id="q" placeholder="Ask anything… or tap the keyboard mic" autocomplete="off" enterkeyhint="send"><button class="send" aria-label="Ask"><svg viewBox="0 0 24 24"><path d="M4 12l16-8-6 16-2-7z"/></svg></button></div></form>
</div></div>

<div class="sheet" id="connsheet"><div class="panel" style="top:auto;max-height:88%">
  <div class="grab"></div>
  <div class="ph"><h2>Settings</h2><button class="more" id="connclose">Done</button></div>
  <div class="set">
    <div class="status" id="connstat"><i class="live" id="connlamp"></i><div><b id="connname">Checking…</b><div class="sub" id="connsub"></div></div></div>
    <div class="lbl">Appearance</div>
    <div class="seg" id="th-seg"><button data-k="light">Light</button><button data-k="dark">Dark</button><button data-k="auto">Auto</button></div>
    <label class="switch">Hide money amounts<input type="checkbox" id="hidesw"></label>
    <div class="lbl">Reconnect</div>
    <form class="codeform" id="codeform2"><input id="code2" inputmode="numeric" autocomplete="one-time-code" maxlength="7" placeholder="6-digit code"><button class="btn">Connect</button></form>
    <div class="or">or</div>
    <button class="btn big ghost" id="rescan"><svg viewBox="0 0 24 24"><path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/></svg>Scan the QR code again</button>
    <div class="scanmsg" id="rescanmsg" style="margin-top:0">If the app stops connecting, use the code or QR in Hub › Settings › Your Phone.</div>
    <button class="btn big ghost" id="reload">Reload the app</button>
  </div>
</div></div>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmtB=n=>n>1e9?(n/1e9).toFixed(1)+" GB":n>1e6?(n/1e6).toFixed(1)+" MB":n>1e3?Math.round(n/1e3)+" KB":n+" B";
const qs=new URLSearchParams(location.search);
const STORED=localStorage.getItem("delilah_pass")||"";
let PASS=qs.get("d")||STORED;
const OLDKEY=localStorage.getItem("delilah_key")||"";
const hashKey=(location.hash.match(/key=([^&]+)/)||[])[1];
const H=x=>Object.assign({"X-Delilah-Device":PASS},x||{});
const I={check:'<svg viewBox="0 0 24 24" style="width:14px;height:14px;stroke:white;stroke-width:3"><path d="M5 12l5 5L20 7"/></svg>',
 cal:'<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="17" rx="3"/><path d="M8 2v4M16 2v4M3 10h18"/></svg>',
 task:'<svg viewBox="0 0 24 24"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>',
 clock:'<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
 bell:'<svg viewBox="0 0 24 24"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10 21a2 2 0 0 0 4 0"/></svg>',
 file:'<svg viewBox="0 0 24 24"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>',
 text:'<svg viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h10"/></svg>',
 dl:'<svg viewBox="0 0 24 24"><path d="M12 4v12M6 10l6 6 6-6M4 20h16"/></svg>',
 chart:'<svg viewBox="0 0 24 24"><path d="M4 20V10M10 20V4M16 20v-7"/></svg>',
 wallet:'<svg viewBox="0 0 24 24"><path d="M19 7V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-3"/><path d="M21 8h-5a4 4 0 0 0 0 8h5z"/></svg>',
 arrow:'<svg viewBox="0 0 24 24"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
 ne:'<svg viewBox="0 0 24 24"><path d="M7 17L17 7M8 7h9v9"/></svg>',
 upa:'<svg viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg>',
 dna:'<svg viewBox="0 0 24 24"><path d="M12 5v14M6 13l6 6 6-6"/></svg>',
 eye:'<svg viewBox="0 0 24 24"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
 eyeoff:'<svg viewBox="0 0 24 24"><path d="M3 3l18 18M10.6 5.1A10 10 0 0 1 12 5c6.4 0 10 7 10 7a17 17 0 0 1-3.2 4M6.6 6.6A17 17 0 0 0 2 12s3.6 7 10 7a9.8 9.8 0 0 0 5.4-1.6M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>',
 repeat:'<svg viewBox="0 0 24 24"><path d="M17 2l4 4-4 4"/><path d="M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4"/><path d="M21 13v2a3 3 0 0 1-3 3H3"/></svg>',
 target:'<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/></svg>',
 bank:'<svg viewBox="0 0 24 24"><path d="M3 10l9-6 9 6M5 10v8M9.5 10v8M14.5 10v8M19 10v8M3 21h18"/></svg>'};

async function api(p,opt){let r;try{r=await fetch(p,Object.assign({headers:H()},opt||{}))}
 catch(e){$("offline").classList.add("on");$("live").classList.add("off");throw e} $("offline").classList.remove("on");$("live").classList.remove("off");
 if(r.status===401){signedOut();throw new Error("401")} if(!r.ok)throw new Error(r.status); return r.json();}
function signedOut(){
 if(STORED&&STORED!==PASS&&!sessionStorage.getItem("delilah_tried")){   // the icon holds an old pass; a re-scan saved a newer one
  sessionStorage.setItem("delilah_tried","1");return location.replace("/?d="+encodeURIComponent(STORED));}
 localStorage.removeItem("delilah_pass");$("connsheet").classList.remove("on");$("sheet").classList.remove("on");
 gate("This phone was signed out","To connect again, type the code from Hub › Settings › Your Phone on the laptop, or scan the QR code.")}
function gate(h,t,net){$("gate").style.display="block";$("app").style.display="none";$("tabs").style.display="none";
 if(h)$("gh").textContent=h; if(t)$("gt").textContent=t; $("retry").hidden=!net;}

// ---------- theme + hidden amounts
function applyTheme(){const t=localStorage.getItem("delilah_theme")||"light";
 const real=t==="auto"?(matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light"):t;
 document.documentElement.dataset.theme=real;$("tc").content=real==="dark"?"#0c0b13":"#f6f5fb";
 document.querySelectorAll("#th-seg button").forEach(b=>b.classList.toggle("on",b.dataset.k===t));}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change",()=>{applyTheme();redraw()});
document.querySelectorAll("#th-seg button").forEach(b=>b.onclick=()=>{localStorage.setItem("delilah_theme",b.dataset.k);applyTheme();redraw()});
applyTheme();
let HIDE=localStorage.getItem("delilah_hide");HIDE=HIDE===null?null:HIDE==="1";
function setHide(v){HIDE=v;localStorage.setItem("delilah_hide",v?"1":"0");$("hidesw").checked=v;redraw()}
$("hidesw").onchange=()=>setHide($("hidesw").checked);
function redraw(){if(cur==="money"&&mData)drawMoney();if(cur==="today"&&tData)drawToday();if(cur==="work"&&wData)drawWork()}

// ---------- scan the code (a photo: iOS only gives live camera to https pages)
const devName=()=>{const u=navigator.userAgent||"";if(/iPad/i.test(u))return "iPad";if(/Android/i.test(u)){const m=u.match(/Android[^;)]*;\s*([^;)]+?)(?:\s+Build\/|\))/i);const mdl=m&&m[1]?m[1].trim():"";return mdl&&!/^(k|wv|mobile)$/i.test(mdl)?mdl:"Android Phone"}if(/iPhone/i.test(u))return "iPhone";return "Phone"};
let scanMsg="scanmsg";
function scan(msgId){scanMsg=msgId;$("scanpick").click()}
$("scan").onclick=()=>scan("scanmsg");
$("rescan").onclick=()=>scan("rescanmsg");
$("scanpick").onchange=async()=>{const f=$("scanpick").files[0];$("scanpick").value="";if(!f)return;
 const m=$(scanMsg);m.className="scanmsg";m.textContent="Reading the code…";
 try{const r=await fetch("/pair-scan?name="+encodeURIComponent(devName()),{method:"POST",headers:{"Content-Type":f.type||"image/jpeg"},body:f});
  const j=await r.json().catch(()=>({}));
  if(!r.ok||!j.token){m.className="scanmsg bad";m.textContent=j.error||"That didn’t work. Try again.";return}
  m.className="scanmsg ok";m.textContent="Connected.";keep(j.token);
  setTimeout(()=>location.replace("/?d="+encodeURIComponent(j.token)),400);
 }catch(e){m.className="scanmsg bad";m.textContent="Can’t reach the laptop. Is this phone on the same Wi-Fi?"}};
async function pairCode(inp,msgId){const code=$(inp).value.replace(/\D/g,"");const m=$(msgId);
 if(code.length!==6){m.className="scanmsg bad";m.textContent="The code has 6 digits.";return}
 m.className="scanmsg";m.textContent="Checking…";$(inp).blur();
 try{const r=await fetch("/pair-code",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({code,name:devName()})});
  const j=await r.json().catch(()=>({}));
  if(!r.ok||!j.token){m.className="scanmsg bad";m.textContent=j.error||"That didn’t work. Try again.";$(inp).value="";return}
  m.className="scanmsg ok";m.textContent="Connected.";keep(j.token);
  setTimeout(()=>location.replace("/?d="+encodeURIComponent(j.token)),400);
 }catch(e){m.className="scanmsg bad";m.textContent="Can’t reach the laptop. Is this phone on the same Wi-Fi?"}}
$("codeform").onsubmit=e=>{e.preventDefault();pairCode("code","scanmsg")};
$("codeform2").onsubmit=e=>{e.preventDefault();pairCode("code2","rescanmsg")};
["code","code2"].forEach((id,i)=>$(id).addEventListener("input",()=>{const v=$(id).value.replace(/\D/g,"").slice(0,6);
 $(id).value=v.length>3?v.slice(0,3)+" "+v.slice(3):v; if(v.length===6)pairCode(id,i?"rescanmsg":"scanmsg")}));
$("retry").onclick=()=>location.reload();
$("offretry").onclick=()=>{$("offline").classList.remove("on");loaders[cur]();refreshBadges()};
$("reload").onclick=()=>location.reload();

// ---------- settings sheet
$("meicon").onclick=async()=>{$("connsheet").classList.add("on");$("connname").textContent="Checking…";$("connsub").textContent="";
 $("hidesw").checked=!!HIDE;applyTheme();
 try{const j=await api("/me");$("connlamp").classList.remove("off");$("connname").textContent="Connected as "+j.name;
  $("connsub").textContent=location.host}
 catch(e){$("connlamp").classList.add("off");$("connname").textContent=e.message==="401"?"Signed out":"Can’t reach the laptop";
  $("connsub").textContent=location.host}};
$("connclose").onclick=()=>$("connsheet").classList.remove("on");
$("connsheet").onclick=e=>{if(e.target.id==="connsheet")$("connsheet").classList.remove("on")};
function keep(p){PASS=p;localStorage.setItem("delilah_pass",p);localStorage.removeItem("delilah_key");
 history.replaceState(null,"","/?d="+encodeURIComponent(p)+location.hash.replace(/#key=[^&]*/,""));
 $("mf").href="/manifest.json?d="+encodeURIComponent(p);}

async function signIn(){
 const key=hashKey?decodeURIComponent(hashKey):(!PASS&&OLDKEY?OLDKEY:"");
 if(key){try{const r=await fetch("/pair",{method:"POST",headers:{"Content-Type":"application/json","X-Delilah-Key":key},
   body:JSON.stringify({name:devName()})});const j=await r.json();
   if(!r.ok||!j.token)return gate("This code has been replaced","Delilah made a new phone key. Open Hub › Settings › Your Phone on the laptop and scan the new code.");
   keep(j.token);history.replaceState(null,"","/?d="+encodeURIComponent(j.token));firstRun=true;}
  catch(e){return gate("Can't reach the laptop","Is it on, with Delilah running, on the same Wi-Fi as this phone?",true)}}
 else if(!PASS)return gate(); else keep(PASS);
 show(loaders[qs.get("tab")]?qs.get("tab"):(localStorage.getItem("delilah_tab")||"today"));
 if(firstRun)note("Connected. Tip: tap Share › Add to Home Screen. The icon stays signed in.",true);
 refreshBadges();
}
let firstRun=false;

// ---------- navigation
const loaders={today:loadToday,planner:loadPlanner,money:loadMoney,work:loadWork,news:loadNews,files:loadShared};
let cur="today";
function show(v){if(v==="sharedfiles"){v="files";sTab="files";localStorage.setItem("delilah_shared","files")}cur=v;localStorage.setItem("delilah_tab",v);
 document.querySelectorAll(".view").forEach(s=>s.classList.toggle("on",s.id==="v-"+v));
 document.querySelectorAll("nav.tabs button").forEach(b=>b.classList.toggle("on",b.dataset.v===v||(v==="news"&&b.dataset.v==="today")));
 window.scrollTo(0,0); loaders[v]();}
document.querySelectorAll("nav.tabs button").forEach(b=>b.onclick=()=>show(b.dataset.v));
function seg(id,cb){document.querySelectorAll("#"+id+" button").forEach(b=>b.onclick=()=>{
 document.querySelectorAll("#"+id+" button").forEach(x=>x.classList.toggle("on",x===b));cb(b.dataset.k);});}
const skel=n=>'<div class="card">'+Array.from({length:n},(_,i)=>`<div class="sk" style="width:${90-i*12}%"></div>`).join("")+'</div>';
const fail=el=>{el.innerHTML='<div class="card"><div class="empty">Couldn’t reach the laptop. Switch tabs to try again.</div></div>'};

// ---------- numbers
const CUR={NGN:"₦",USD:"$",GBP:"£",EUR:"€"};
function cash(v,cur,short,force){if(v==null)return "—";cur=cur||"NGN";const sym=CUR[cur]??cur+" ";
 if(HIDE&&!force)return sym+"•••••";const a=Math.abs(v);let t;
 if(short&&a>=1e6)t=(a/1e6).toFixed(a>=1e7?1:2).replace(/\.?0+$/,"")+"m";
 else if(short&&a>=1e4)t=Math.round(a/1e3)+"k";
 else t=a.toLocaleString("en-US",{maximumFractionDigits:a%1&&a<1e4?2:0});
 return (v<0?"−":"")+sym+t}
const pct=(v,t)=>{const p=100*v/(t||1);return p>0&&p<1?"<1%":Math.round(p)+"%"};
const cum=a=>{let s=0;return a.map(v=>s+=v)};
function niceMax(v){if(v<=0)return 1;const e=Math.pow(10,Math.floor(Math.log10(v))),f=v/e;return (f<=1?1:f<=2?2:f<=2.5?2.5:f<=5?5:10)*e}
const css=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim();

// ---------- charts (SVG, drawn to the card's width; tap or drag for values)
function tipAt(wrap,x,html){let t=wrap.querySelector(".tip");if(!t){t=document.createElement("div");t.className="tip";wrap.appendChild(t)}
 t.innerHTML=html;t.classList.add("on");const w=t.offsetWidth,W=wrap.clientWidth;t.style.left=Math.max(0,Math.min(W-w,x-w/2))+"px";t.style.top=(-t.offsetHeight-8)+"px";}
function tipOff(wrap){const t=wrap.querySelector(".tip");if(t)t.classList.remove("on")}
function track(wrap,onX,onEnd){const at=e=>{const r=wrap.getBoundingClientRect(),p=e.touches?e.touches[0]:e;return p.clientX-r.left};
 wrap.onpointerdown=e=>{onX(at(e))};wrap.onpointermove=e=>{if(e.pointerType==="mouse"||e.buttons)onX(at(e))};
 wrap.onpointerleave=()=>onEnd();document.addEventListener("pointerdown",e=>{if(!wrap.contains(e.target))onEnd()},{passive:true})}

// line/area: series = [{vals, color, dash, area, label}], n = points on the x axis
function lineChart(wrap,series,n,opt){const W=wrap.clientWidth||320,Hh=opt.h||170,pt=8,pb=24,ih=Hh-pt-pb;
 const mx=niceMax(Math.max(1,...series.flatMap(s=>s.vals)));const X=i=>n<=1?0:i*W/(n-1),Y=v=>pt+ih-ih*v/mx;
 let g="";for(const f of [0,.5,1]){const y=Y(mx*f);g+=`<line class="gl" x1="0" x2="${W}" y1="${y}" y2="${y}" ${f?'stroke-dasharray="2 4"':''}/>`;
  if(f)g+=`<text x="0" y="${y-5}">${esc(opt.fy(mx*f))}</text>`}
 let ax="";for(const i of opt.ticks){ax+=`<text x="${X(i)}" y="${Hh-6}" text-anchor="${i===0?"start":i===n-1?"end":"middle"}">${esc(opt.fx(i))}</text>`}
 let p="",defs="";series.forEach((s,k)=>{if(!s.vals.length)return;const pts=s.vals.map((v,i)=>`${X(i).toFixed(1)},${Y(v).toFixed(1)}`);
  if(s.area){defs+=`<linearGradient id="ga${k}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${s.color}" stop-opacity=".22"/><stop offset="1" stop-color="${s.color}" stop-opacity="0"/></linearGradient>`;
   p+=`<path d="M${pts[0]} L${pts.join(" L")} L${X(s.vals.length-1)},${Y(0)} L0,${Y(0)}Z" fill="url(#ga${k})"/>`}
  p+=`<polyline points="${pts.join(" ")}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" ${s.dash?'stroke-dasharray="4 4"':''}/>`;
  if(s.end){const i=s.vals.length-1;p+=`<circle cx="${X(i)}" cy="${Y(s.vals[i])}" r="5" fill="${s.color}" stroke="${css("--card")}" stroke-width="2"/>`}});
 wrap.innerHTML=`<svg viewBox="0 0 ${W} ${Hh}" height="${Hh}"><defs>${defs}</defs>${g}${p}${ax}<g class="hov" style="display:none"><line x1="0" x2="0" y1="${pt}" y2="${pt+ih}" stroke="${css("--ink3")}" stroke-width="1"/>${series.map(s=>`<circle r="4.5" fill="${s.color}" stroke="${css("--card")}" stroke-width="2"/>`).join("")}</g></svg>`;
 const hov=wrap.querySelector(".hov"),line=hov.querySelector("line"),dots=hov.querySelectorAll("circle");
 track(wrap,x=>{const i=Math.max(0,Math.min(n-1,Math.round(x/W*(n-1))));hov.style.display="";line.setAttribute("x1",X(i));line.setAttribute("x2",X(i));
  series.forEach((s,k)=>{const ok=i<s.vals.length;dots[k].style.display=ok?"":"none";if(ok){dots[k].setAttribute("cx",X(i));dots[k].setAttribute("cy",Y(s.vals[i]))}});
  tipAt(wrap,X(i),opt.tip(i))},()=>{hov.style.display="none";tipOff(wrap)})}

// grouped or stacked columns: cols = [{label, parts:[{v,color,name}], strong}]
function colChart(wrap,cols,opt){const W=wrap.clientWidth||320,Hh=opt.h||150,pt=8,pb=22,ih=Hh-pt-pb,n=cols.length,gap=opt.gap??(n>12?3:10);
 const tot=c=>opt.stack?c.parts.reduce((s,p)=>s+p.v,0):Math.max(...c.parts.map(p=>p.v));
 const mx=niceMax(Math.max(opt.min||1,...cols.map(tot)));const cw=(W-gap*(n-1))/n,Y=v=>ih*v/mx;
 let g="";for(const f of [.5,1]){const y=pt+ih-Y(mx*f);g+=`<line class="gl" x1="0" x2="${W}" y1="${y}" y2="${y}" stroke-dasharray="2 4"/><text x="0" y="${y-5}">${esc(opt.fy(mx*f))}</text>`}
 g+=`<line class="gl" x1="0" x2="${W}" y1="${pt+ih}" y2="${pt+ih}"/>`;
 let b="";cols.forEach((c,i)=>{const x0=i*(cw+gap);
  if(opt.stack){let y=pt+ih;c.parts.forEach((p,k)=>{const h=Y(p.v);if(h<.5)return;const top=k===c.parts.length-1||c.parts.slice(k+1).every(q=>Y(q.v)<.5);
    b+=bar(x0,y-h,cw,h,p.color,top);y-=h+(h>2?1.5:0)})}
  else{const m=c.parts.length,bw=(cw-2*(m-1))/m;c.parts.forEach((p,k)=>{const h=Y(p.v);if(h>=.5)b+=bar(x0+k*(bw+2),pt+ih-h,bw,h,p.color,true)})}
  if(c.label)b+=`<text x="${x0+cw/2}" y="${Hh-6}" text-anchor="middle" style="${c.strong?`fill:${css("--ink")};font-weight:600`:""}">${esc(c.label)}</text>`});
 wrap.innerHTML=`<svg viewBox="0 0 ${W} ${Hh}" height="${Hh}">${g}<rect class="hl" x="0" y="${pt}" width="${cw}" height="${ih}" rx="6" fill="${css("--well")}" style="display:none"/>${b}</svg>`;
 const hl=wrap.querySelector(".hl");
 track(wrap,x=>{const i=Math.max(0,Math.min(n-1,Math.floor(x/(cw+gap))));const c=cols[i];
  hl.setAttribute("x",i*(cw+gap)-Math.min(gap/2,3));hl.setAttribute("width",cw+Math.min(gap,6));hl.style.display="";
  tipAt(wrap,i*(cw+gap)+cw/2,opt.tip(c,i))},()=>{hl.style.display="none";tipOff(wrap)})}
function bar(x,y,w,h,c,top){const r=Math.min(4,w/2,h);return top?`<path d="M${x},${y+h} V${y+r} Q${x},${y} ${x+r},${y} H${x+w-r} Q${x+w},${y} ${x+w},${y+r} V${y+h}Z" fill="${c}"/>`
 :`<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${c}"/>`}

// donut: parts = [{v,color,name}], 2px surface gaps
function donut(wrap,parts,center,opt){const S=128,r=52,sw=16,C=2*Math.PI*r,tot=parts.reduce((s,p)=>s+p.v,0)||1;let a=0,s="";
 const segs=parts.map(p=>{const len=C*p.v/tot,gap=parts.length>1?Math.min(3,len/2):0,o={p,start:a,len};
  s+=`<circle cx="${S/2}" cy="${S/2}" r="${r}" fill="none" stroke="${p.color}" stroke-width="${sw}" stroke-dasharray="${Math.max(0,len-gap)} ${C}" stroke-dashoffset="${-a}" transform="rotate(-90 ${S/2} ${S/2})"/>`;a+=len;return o});
 wrap.innerHTML=`<svg viewBox="0 0 ${S} ${S}" height="${S}"><circle cx="${S/2}" cy="${S/2}" r="${r}" fill="none" stroke="${css("--well")}" stroke-width="${sw}"/>${s}
  <text x="${S/2}" y="${S/2-2}" text-anchor="middle" style="font-size:17px;font-weight:600;fill:${css("--ink")}">${esc(center[0])}</text>
  <text x="${S/2}" y="${S/2+16}" text-anchor="middle">${esc(center[1])}</text></svg>`;
 if(opt&&opt.tip)wrap.onpointerdown=e=>{const rc=wrap.getBoundingClientRect(),dx=e.clientX-rc.left-S/2,dy=e.clientY-rc.top-S/2;
  let ang=Math.atan2(dy,dx)+Math.PI/2;if(ang<0)ang+=2*Math.PI;const at=ang/(2*Math.PI)*C;const hit=segs.find(g=>at>=g.start&&at<g.start+g.len);
  if(hit&&Math.abs(Math.hypot(dx,dy)-r)<sw)tipAt(wrap,S/2,opt.tip(hit.p));else tipOff(wrap)}}

function ring(wrap,pct,color,big,small,S){S=S||112;const r=S/2-9,C=2*Math.PI*r,len=C*Math.max(0,Math.min(1,pct));
 wrap.innerHTML=`<svg viewBox="0 0 ${S} ${S}" height="${S}"><circle cx="${S/2}" cy="${S/2}" r="${r}" fill="none" stroke="${css("--well")}" stroke-width="10"/>
  <circle cx="${S/2}" cy="${S/2}" r="${r}" fill="none" stroke="${color}" stroke-width="10" stroke-linecap="round" stroke-dasharray="${len} ${C}" transform="rotate(-90 ${S/2} ${S/2})"/>
  <text x="${S/2}" y="${S/2+(small?2:7)}" text-anchor="middle" style="font-size:${S>90?22:15}px;font-weight:600;fill:${css("--ink")}">${esc(big)}</text>
  ${small?`<text x="${S/2}" y="${S/2+18}" text-anchor="middle">${esc(small)}</text>`:""}</svg>`}

function spark(el,vals,prev,color){const W=el.clientWidth||140,Hh=el.clientHeight||38,n=Math.max(vals.length,prev.length,2);
 const mx=Math.max(1,...vals,...prev),X=i=>i*W/(n-1),Y=v=>Hh-2-(Hh-4)*v/mx,pts=a=>a.map((v,i)=>`${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join(" ");
 el.innerHTML=`<svg viewBox="0 0 ${W} ${Hh}"><defs><linearGradient id="sg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${color}" stop-opacity=".2"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
  ${prev.length?`<polyline points="${pts(prev)}" fill="none" stroke="${css("--prev")}" stroke-width="1.5" stroke-dasharray="3 3"/>`:""}
  ${vals.length?`<path d="M0,${Y(0)} L${pts(vals).replace(/ /g," L")} L${X(vals.length-1)},${Y(0)}Z" fill="url(#sg)"/><polyline points="${pts(vals)}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="${X(vals.length-1)}" cy="${Y(vals[vals.length-1])}" r="3.5" fill="${color}" stroke="${css("--card")}" stroke-width="2"/>`:""}</svg>`}

function deltaChip(now,then,label){if(!then)return `<span class="delta flat">No ${esc(label)} to compare</span>`;const d=(now-then)/then,p=Math.round(Math.abs(d)*100);
 if(p<3)return `<span class="delta flat">Same as ${esc(label)}</span>`;
 return `<span class="delta ${d>0?"up":"down"}">${d>0?I.upa:I.dna}${p>999?">999":p}% vs ${esc(label)}</span>`}

// ---------- Today
const cap=x=>String(x||"").charAt(0).toUpperCase()+String(x||"").slice(1);
function taskTile(t){const when=t.when?(t.overdue?"Was due ":"Due ")+t.when:"No due time";
 return `<div class="tile" data-t="${t.id}"><button class="chk ${t.priority==="urgent"?"pu":t.priority==="high"?"ph":""}" onclick="done(${t.id},this)" aria-label="Done"></button>
 <div class="m"><div class="t">${esc(t.title)}</div><div class="d ${t.overdue?"late":""}">${esc(when)}${t.from?" · from "+esc(t.from):""}</div></div>
 <span class="pill p-${esc(t.priority)}">${esc(cap(t.priority))}</span></div>`}
async function done(id,el){el.classList.add("done");el.innerHTML=I.check;const row=el.closest(".tile");row.classList.add("done-row");
 try{await api("/api/task/done",{method:"POST",headers:H({"Content-Type":"application/json"}),body:JSON.stringify({id})});
  setTimeout(()=>{row.remove();refreshBadges()},700)}catch(e){el.classList.remove("done");el.innerHTML="";row.classList.remove("done-row")}}
let tData=null;
async function loadToday(){
 if(!tData)$("t-next").innerHTML=skel(3);
 try{tData=await api("/api/today")}catch(e){if(e.message!=="401"&&!tData)fail($("t-next"));return}
 if(HIDE===null)HIDE=!!(tData.money&&tData.money.hide);
 drawToday()}
function drawToday(){const d=tData;
 $("t-date").textContent=d.date+(d.counts.tasks?` · ${d.counts.tasks} task${d.counts.tasks===1?"":"s"} open`:"");
 $("t-hello").textContent=d.hello.replace(/^Good (morning|afternoon|evening)/,m=>m)+"";
 const nx=d.next,c=d.counts;
 $("t-next").innerHTML=`<div class="feature" onclick="show('planner')"><span class="tag">${I.clock}${esc(nx?nx.when:"Nothing scheduled")}</span>
  <button class="go" aria-label="Open planner">${I.ne}</button>
  <div class="t">${esc(nx?nx.title:"Your calendar is clear")}</div><div class="s">${esc(nx?(nx.where||"On your calendar"):"Nothing else on the calendar today")}</div>
  <div class="inner"><div><b class="num">${c.tasks}</b><span>tasks open</span></div>
  <div class="${c.urgent||c.overdue?"warn":""}"><b class="num">${c.urgent||c.overdue}</b><span>${c.urgent?"urgent":"overdue"}</span></div>
  <div onclick="event.stopPropagation();show('sharedfiles')"><b class="num">${d.files_waiting}</b><span>files waiting</span></div></div></div>`;
 const m=d.money,w=d.work;let mon="";
 if(m){const mo=m.month.slice(0,3);mon=`<div class="mini" onclick="show('money')"><div class="sq c-violet">${I.wallet}</div><div class="lab">Spent in ${esc(m.month)}</div>
  <div class="val num">${cash(m.spent,"NGN",true)}</div><div class="dl">${m.last_same?(m.spent>m.last_same?`<span class="up">▲</span> `:`<span class="down">▼</span> `)+cash(Math.abs(m.spent-m.last_same),"NGN",true)+" vs last month":"First month tracked"}</div>
  <div class="spark" id="t-spark"></div><a class="open">Money<i>${I.arrow}</i></a></div>`}
 $("t-duo").innerHTML=mon+`<div class="mini" onclick="show('work')"><div class="sq c-green">${I.chart}</div><div class="lab">Work today</div>
  <div class="val num">${esc(w.total_fmt)}</div><div class="dl">${w.top?esc(w.top.name)+" most":"Nothing tracked yet"}</div>
  <div class="spark" id="t-ring" style="display:flex;align-items:center;gap:10px"></div><a class="open">Work<i>${I.arrow}</i></a></div>`;
 if(m)spark($("t-spark"),cum(m.daily),cum(m.daily_last).slice(0,Math.max(m.daily.length,1)),css("--spend"));
 const tot=w.groups.reduce((s,g)=>s+g.seconds,0);
 $("t-ring").innerHTML=tot?`<div class="split" style="flex:1;margin:0">${w.groups.filter(g=>g.seconds>0).map(g=>`<i style="width:${100*g.seconds/tot}%;background:${g.color}"></i>`).join("")}</div><b style="font-size:14px" class="num">${w.productive_pct}%</b>`
  :`<div class="split" style="flex:1;margin:0;background:var(--well)"></div>`;
 $("t-tasks").innerHTML=(d.tasks.length?d.tasks.map(taskTile).join(""):'<div class="tile"><div class="sq c-green">'+I.check.replace('stroke:white','stroke:currentColor')+'</div><div class="m"><div class="t">You’re all caught up</div><div class="d">Add a task in Planner, or ask Delilah</div></div></div>')+
  d.alarms.map(a=>`<div class="tile"><div class="sq c-amber">${a.kind==="alarm"?I.bell:I.clock}</div><div class="m"><div class="t">${esc(a.label)}</div><div class="d">${esc(cap(a.kind))}</div></div><div class="r">${esc(a.when)}</div></div>`).join("");
 const h=d.headline;
 $("t-news").innerHTML=h?`<a class="story" href="${esc(h.url)}" target="_blank" rel="noopener noreferrer"><div class="k" style="color:${h.color}">${esc(h.topic)}</div><div class="h">${esc(h.title)}</div><div class="mm">${esc(h.source)}${h.more?` +${h.more}`:""} · ${esc(h.when)} ago</div></a>`:'<div class="empty">No edition yet today.</div>';
}

// ---------- Planner
let pData=null,pTab="tasks";
seg("p-seg",k=>{pTab=k;$("p-add").style.display=k==="tasks"?"flex":"none";drawPlanner()});
$("p-add").onsubmit=async e=>{e.preventDefault();const t=$("p-new").value.trim();if(!t)return;$("p-new").value="";
 try{await api("/api/task/add",{method:"POST",headers:H({"Content-Type":"application/json"}),body:JSON.stringify({title:t})});loadPlanner()}catch(e){}};
async function loadPlanner(){if(!pData)$("p-list").innerHTML=skel(5);
 try{pData=await api("/api/planner")}catch(e){if(e.message!=="401")fail($("p-list"));return} drawPlanner();refreshBadges(pData)}
const tm=s=>new Date(s*1000).toLocaleTimeString("en-US",{hour:"numeric",minute:"2-digit"});
function drawPlanner(){if(!pData)return;const c=pData.counts;
 $("p-sub").textContent=`${c.tasks} open task${c.tasks===1?"":"s"}${c.urgent?` · ${c.urgent} urgent`:""} · ${c.events_today} event${c.events_today===1?"":"s"} today`;
 let h="";
 if(pTab==="tasks"){h=pData.tasks.length?'<div class="tiles">'+pData.tasks.map(taskTile).join("")+'</div>':'<div class="card"><div class="empty">No open tasks. Add one above.</div></div>'}
 else if(pTab==="cal"){let last="";
  for(const e of pData.events){const day=new Date(e.start*1000).toLocaleDateString("en-GB",{weekday:"long",day:"numeric",month:"short"});
   if(day!==last){h+=`${last?"</div>":""}<div class="sec" style="margin-top:${last?20:4}px"><h2 style="font-size:15px;color:var(--ink2)">${esc(day)}</h2></div><div class="tiles">`;last=day}
   h+=`<div class="tile"><div class="sq c-sky">${I.cal}</div><div class="m"><div class="t">${esc(e.title)}</div><div class="d">${e.all_day?"All day":tm(e.start)+(e.end?" – "+tm(e.end):"")}${e.where?" · "+esc(e.where):""}</div></div></div>`}
  h=h?h+"</div>":'<div class="card"><div class="empty">Nothing on the calendar this week.</div></div>'}
 else{h=pData.alarms.length?'<div class="tiles">'+pData.alarms.map(a=>`<div class="tile"><div class="sq c-amber">${a.kind==="alarm"?I.bell:I.clock}</div><div class="m"><div class="t">${esc(a.label)}</div><div class="d">${esc(cap(a.kind))}</div></div><div class="r">${esc(a.when)}</div></div>`).join("")+'</div>':'<div class="card"><div class="empty">No reminders, alarms or timers. Ask Delilah to set one.</div></div>'}
 $("p-list").innerHTML=h;}

// ---------- Money
let mData=null;
async function loadMoney(){if(!mData)$("m-wallet").innerHTML='<div class="sk" style="width:40%;opacity:.4"></div><div class="sk" style="width:70%;height:30px;opacity:.4"></div>';
 try{mData=await api("/api/money")}catch(e){if(e.message!=="401"&&!mData)fail($("m-trend"));return}
 if(HIDE===null)HIDE=!!mData.hide;
 drawMoney()}
function drawMoney(){const d=mData,mo=d.month.slice(0,3);
 const prevName=new Date(new Date().getFullYear(),new Date().getMonth()-1,1).toLocaleDateString("en-GB",{month:"long"});
 $("m-h").textContent=d.month;$("m-sub").textContent=`Day ${d.day} of ${d.month_days}`;
 $("m-wallet").innerHTML=`<div class="l">Total balance<button class="eye" onclick="setHide(!HIDE)" aria-label="${HIDE?"Show":"Hide"} amounts">${HIDE?I.eye:I.eyeoff}</button></div>
  <div class="b num">${cash(d.total)}</div>
  <div class="row2"><div><span>${I.upa}Spent</span><b class="num">${cash(d.spent,"NGN",true)}</b></div><div><span>${I.dna}Received</span><b class="num">${cash(d.received,"NGN",true)}</b></div></div>`;
 $("m-pace").textContent=d.spent?"On pace for "+cash(d.pace,"NGN",true):"";
 // cumulative spend: this month vs last month
 const a=cum(d.daily),b=cum(d.daily_last),n=Math.max(d.month_days,b.length);
 $("m-trend").innerHTML=`<div style="display:flex;align-items:flex-end;justify-content:space-between;gap:10px;margin-bottom:16px"><div><div class="lede" style="margin:0 0 2px;font-size:13.5px">Spent so far</div><div class="big num">${cash(d.spent)}</div></div>${deltaChip(d.spent,d.last_same,"last month")}</div>
  <div class="chart" id="m-line"></div>
  <div class="legend"><span><i style="background:var(--spend)"></i>${esc(d.month)}</span><span><i class="dash"></i>${esc(prevName)} · <b class="num">${cash(d.last_total,"NGN",true)}</b></span></div>`;
 const dd=i=>`${i+1} ${mo}`;
 lineChart($("m-line"),[{vals:b,color:css("--prev"),dash:true,label:prevName},{vals:a,color:css("--spend"),area:true,end:true,label:d.month}],n,
  {h:170,ticks:[0,7,14,21,n-1],fx:i=>String(i+1),fy:v=>HIDE?"":cash(v,"NGN",true,true),
   tip:i=>`<b>Day ${i+1}</b><br>${i<a.length?`<i style="background:${css("--spend")}"></i>${esc(mo)} ${cash(a[i],"NGN",true)}${d.daily[i]?` <span style="opacity:.7">(+${cash(d.daily[i],"NGN",true)})</span>`:""}<br>`:""}${i<b.length?`<i class="dash" style="background:${css("--prev")}"></i>${esc(prevName.slice(0,3))} ${cash(b[i],"NGN",true)}`:""}`});
 // categories
 const cats=d.categories,top=cats.slice(0,5),rest=cats.slice(5).reduce((s,c)=>s+c.amount,0);
 const parts=top.map(c=>({v:c.amount,color:c.color,name:c.name}));if(rest>0)parts.push({v:rest,color:css("--prev"),name:"Other"});
 $("m-cats").innerHTML=cats.length?`<div class="donutwrap"><div class="chart" id="m-donut"></div><div class="legend">${parts.map(p=>`<span><i style="background:${p.color}"></i><em>${esc(p.name)}</em><b class="num">${pct(p.v,d.spent)}</b></span>`).join("")}</div></div>
  <div style="margin-top:14px">${cats.map(c=>`<div class="hbar"><div class="n"><i style="background:${c.color}"></i>${esc(c.name)}</div><div class="v num">${cash(c.amount,"NGN",true)}</div><div class="tr"><i style="width:${Math.max(1.5,100*c.amount/cats[0].amount)}%;background:${c.color}"></i></div></div>`).join("")}</div>`
  :'<div class="empty">No spending this month yet.</div>';
 if(cats.length)donut($("m-donut"),parts,[cash(d.spent,"NGN",true),"spent"],{tip:p=>`<i style="background:${p.color}"></i><b>${esc(p.name)}</b><br>${cash(p.v)} · ${pct(p.v,d.spent)}`});
 // budgets
 $("m-budgets-wrap").hidden=!d.budgets.length;
 $("m-budgets").innerHTML=d.budgets.map(b=>`<div class="hbar"><div class="n"><i style="background:${b.color}"></i>${esc(b.category)}</div>
  <div class="v num">${cash(b.spent,"NGN",true)}<small>of ${cash(b.amount,"NGN",true)}</small></div><div class="tr"><i class="${b.pct>1?"over":""}" style="width:${Math.min(100,100*b.pct)}%;background:${b.color}"></i></div></div>`).join("");
 // months
 const spend=css("--spend"),earn=css("--earn");
 $("m-months").innerHTML=`<div class="chart" id="m-bars"></div><div class="legend"><span><i style="background:var(--spend)"></i>Spent</span><span><i style="background:var(--earn)"></i>Received</span></div>`;
 colChart($("m-bars"),d.months.map(x=>({label:x.label,strong:x.now,parts:[{v:x.out,color:spend,name:"Spent"},{v:x.in,color:earn,name:"Received"}],raw:x})),
  {h:160,fy:v=>HIDE?"":cash(v,"NGN",true,true),tip:c=>`<b>${esc(c.label)}${c.strong?" so far":""}</b><br><i style="background:${spend}"></i>Spent ${cash(c.raw.out,"NGN",true)}<br><i style="background:${earn}"></i>Received ${cash(c.raw.in,"NGN",true)}`});
 // recent
 $("m-recent").innerHTML=d.recent.length?d.recent.slice(0,12).map(t=>`<div class="row"><div class="sq" style="--t:${t.color}">${t.dir==="in"?I.dna:I.upa}</div>
  <div class="m"><div class="t">${esc(t.party)}</div><div class="d">${esc(t.category)} · ${esc(t.account)}</div></div>
  <div class="r num ${t.dir==="in"?"amt-in":""}">${t.dir==="in"?"+":"−"}${cash(t.amount,t.currency).replace("−","")}<small>${esc(t.when)}</small></div></div>`).join(""):'<div class="empty">Nothing in the last 30 days.</div>';
 // subscriptions
 $("m-subs-wrap").hidden=!d.subs.length;
 $("m-subs").innerHTML=d.subs.map(s=>`<div class="tile"><div class="sq c-peach">${I.repeat}</div><div class="m"><div class="t">${esc(s.name)}</div>
  <div class="d">${esc(cap(s.cycle))}${s.days!=null?" · "+(s.days===0?"due today":s.days===1?"due tomorrow":`in ${s.days} days`):""}</div></div><div class="r num" style="color:var(--ink);font-weight:500;font-size:14.5px">${s.amount!=null?cash(s.amount,s.currency):""}</div></div>`).join("");
 // goals
 $("m-goals-wrap").hidden=!d.goals.length;
 $("m-goals").innerHTML=d.goals.map(g=>`<div class="hbar"><div class="n"><i style="background:var(--earn)"></i>${esc(g.name)}</div><div class="v num">${cash(g.saved,"NGN",true)}<small>of ${cash(g.target,"NGN",true)}</small></div>
  <div class="tr"><i style="width:${Math.max(1.5,100*g.pct)}%;background:var(--earn)"></i></div></div>`).join("");
 // accounts
 const amx=Math.max(1,...d.accounts.map(x=>Math.abs(x.current||0)));
 $("m-accts").innerHTML=d.accounts.length?d.accounts.map(x=>`<div class="row"><div class="sq c-sky">${I.bank}</div><div class="m"><div class="t">${esc(x.name)}</div>
  <div class="d">${x.as_of?"Updated "+esc(x.as_of):"Balance not set"}</div></div><div class="r num">${cash(x.current,x.currency)}</div></div>`).join(""):'<div class="empty">No accounts yet. Add them in Hub › Money.</div>';
}

// ---------- Work
let wSpan="today",wData=null;
seg("w-seg",k=>{wSpan=k;loadWork()});
async function loadWork(){
 if(!wData)$("w-hero").innerHTML='<div class="sk"></div><div class="sk" style="width:60%"></div>';
 try{wData=await api("/api/work?span="+wSpan)}catch(e){if(e.message!=="401"&&!wData)fail($("w-hero"));return}
 drawWork()}
function drawWork(){const d=wData;
 $("w-h").textContent=wSpan==="week"?"This week":"Today";
 const tot=d.total,G=["productive","neutral","leisure"],col=k=>d.group_meta[k].color,gm=d.groups.reduce((m,g)=>(m[g.key]=g,m),{});
 $("w-hero").innerHTML=`<div class="ringrow"><div class="chart" id="w-ring"></div><div class="m"><div class="lede" style="margin:0;font-size:13.5px">${wSpan==="week"?"Last 7 days":"At the laptop"}</div>
  <div class="big num">${esc(d.total_fmt)}</div><div class="legend" style="flex-direction:column;gap:5px;margin-top:8px">${G.map(g=>`<span><i style="background:${col(g)}"></i>${esc(d.group_meta[g].label)} <b class="num">${gm[g]?esc(gm[g].fmt):"0m"}</b></span>`).join("")}</div></div></div>`;
 ring($("w-ring"),tot?d.productive_pct/100:0,col("productive"),d.productive_pct+"%","productive");
 const T=x=>{const s=Math.round(x),h=Math.floor(s/3600),m=Math.round(s%3600/60);return h?`${h}h ${String(m).padStart(2,"0")}m`:`${m}m`};
 const tipCol=(c)=>`<b>${esc(c.full)}</b>`+c.parts.filter(p=>p.v>0).map(p=>`<br><i style="background:${p.color}"></i>${esc(p.name)} ${T(p.v)}`).join("")+(c.parts.some(p=>p.v>0)?"":"<br>Nothing tracked");
 if(wSpan==="today"&&d.hours.length){$("w-th").textContent="Through the day";const hs=d.hours.slice(6);
  $("w-time").innerHTML=`<div class="chart" id="w-cols"></div><div class="legend">${G.map(g=>`<span><i style="background:${col(g)}"></i>${esc(d.group_meta[g].label)}</span>`).join("")}</div>`;
  colChart($("w-cols"),hs.map(h=>({label:h.hour%3===0?(h.hour%12||12)+(h.hour<12?"a":"p"):"",full:`${h.hour%12||12} ${h.hour<12?"AM":"PM"}`,parts:G.map(g=>({v:h.groups[g],color:col(g),name:d.group_meta[g].label}))})),
   {stack:true,h:150,min:900,gap:3,fy:v=>T(v),tip:tipCol})}
 else{$("w-th").textContent="Last 7 days";
  $("w-time").innerHTML=`<div class="chart" id="w-cols"></div><div class="legend">${G.map(g=>`<span><i style="background:${col(g)}"></i>${esc(d.group_meta[g].label)}</span>`).join("")}</div>`;
  colChart($("w-cols"),d.week.map(x=>({label:x.day,full:x.day,strong:x.day==="Today",parts:G.map(g=>({v:x.groups[g],color:col(g),name:d.group_meta[g].label}))})),
   {stack:true,h:160,min:3600,gap:12,fy:v=>T(v),tip:tipCol})}
 const mx=Math.max(1,...d.activities.map(a=>a.seconds));
 $("w-acts").innerHTML=d.activities.length?d.activities.map(a=>`<div class="hbar"><div class="n"><i style="background:${a.color}"></i>${esc(a.name)}</div><div class="v num">${esc(a.fmt)}</div><div class="tr"><i style="width:${100*a.seconds/mx}%;background:${a.color}"></i></div></div>`).join(""):'<div class="empty">Nothing yet.</div>';
 $("w-top").innerHTML=d.top.length?d.top.map(t=>`<div class="row"><div class="sq" style="--t:${t.color}">${I.chart}</div><div class="m"><div class="t">${esc(t.label)}</div><div class="d">${esc(t.app)} · ${esc(t.activity)}</div></div><div class="r num">${esc(t.fmt)}</div></div>`).join(""):'<div class="empty">Nothing yet.</div>';
}

// ---------- News
let nData=null,nTab="local";
seg("n-seg",k=>{nTab=k;drawNews()});
async function loadNews(){if(!nData)$("n-list").innerHTML=skel(6);
 try{nData=await api("/api/news")}catch(e){if(e.message!=="401")fail($("n-list"));return} drawNews()}
function drawNews(){if(!nData)return;$("n-sub").textContent=nData.edition||"No edition yet today";
 $("n-recap").hidden=!nData.recap;$("n-recap").innerHTML=`<div class="ch"><h3>In summary</h3></div><div class="recap">${esc(nData.recap)}</div>`;
 const list=nData[nTab]||[];
 $("n-list").innerHTML=list.length?list.map(s=>`<a class="story" href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">
  <div class="k" style="color:${s.color}">${esc(s.topic)}</div><div class="h">${esc(s.title)}</div>${s.descr?`<div class="p">${esc(s.descr)}</div>`:""}
  <div class="mm">${esc(s.source)}${s.more?` +${s.more} more`:""} · ${esc(s.when)} ago</div></a>`).join(""):'<div class="empty">No stories here yet.</div>';}

// ---------- Shared: clipboard + files
let known=new Set(JSON.parse(localStorage.getItem("delilah_seen_items")||"[]"));
function markSeen(items){items.forEach(i=>known.add(i.id));localStorage.setItem("delilah_seen_items",JSON.stringify([...known].slice(-300)));$("b-files").hidden=true}
function copyText(t){if(navigator.clipboard&&window.isSecureContext)return navigator.clipboard.writeText(t);
 const a=document.createElement("textarea");a.value=t;a.setAttribute("readonly","");a.style.position="fixed";a.style.opacity="0";
 document.body.appendChild(a);a.select();a.setSelectionRange(0,t.length);document.execCommand("copy");a.remove();return Promise.resolve()}
let sTab=localStorage.getItem("delilah_shared")||"clip",cKind="",cVer="",cTimer=null;
seg("s-seg",k=>{sTab=k;localStorage.setItem("delilah_shared",k);loadShared()});
function loadShared(){
 document.querySelectorAll("#s-seg button").forEach(b=>b.classList.toggle("on",b.dataset.k===sTab));
 $("s-clip").hidden=sTab!=="clip";$("s-files").hidden=sTab!=="files";
 $("s-h").textContent=sTab==="clip"?"Clipboard":"Files";
 $("s-sub").textContent=sTab==="clip"?"Copied on the laptop or this phone, newest first":"Between this phone and the laptop, over your Wi-Fi";
 clearInterval(cTimer);
 if(sTab==="clip"){cVer="";loadClips();cTimer=setInterval(()=>{if(cur==="files"&&sTab==="clip"&&!document.hidden)loadClips()},4000)}
 else loadFiles();}
const IC={copy:'<svg viewBox="0 0 24 24"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>',
 ok:'<svg viewBox="0 0 24 24"><path d="M5 12l5 5L20 7"/></svg>',
 pin:'<svg viewBox="0 0 24 24"><path d="M9 4h6l-1 6 3 3v2H7v-2l3-3zM12 15v5"/></svg>',
 del:'<svg viewBox="0 0 24 24"><path d="M5 7h14M10 11v6M14 11v6M7 7l1 12a2 2 0 0 0 2 2h4a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/></svg>',
 phone:'<svg viewBox="0 0 24 24"><rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/></svg>',
 laptop:'<svg viewBox="0 0 24 24"><rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/></svg>'};
const ago=ts=>{const s=Date.now()/1000-ts;return s<60?"just now":s<3600?Math.floor(s/60)+" min ago":s<86400?Math.floor(s/3600)+" h ago":new Date(ts*1000).toLocaleDateString("en-GB",{day:"numeric",month:"short"})};
let cItems=[];
async function loadClips(force){
 const q=$("c-q").value.trim();
 let d;try{d=await api(`/api/clips?limit=150&kind=${encodeURIComponent(cKind)}&q=${encodeURIComponent(q)}`)}catch(e){if(e.message!=="401"&&!cItems.length)fail($("c-list"));return}
 const sig=d.version+"|"+cKind+"|"+q; if(sig===cVer&&!force)return; cVer=sig; cItems=d.items;
 $("c-list").innerHTML=d.items.length?d.items.map((c,i)=>`<div class="clip">
  <div class="m" onclick="clipCopy(${i},this.parentNode.querySelector('.iconbtn'))"><div class="t ${c.kind==="code"||c.kind==="error"?"code":c.kind==="url"?"url":""}">${esc(c.preview)}</div>
  <div class="d"><span class="info">${c.source==="iphone"?IC.phone:IC.laptop}${c.source==="iphone"?esc(c.device||"iPhone"):"Laptop"} · ${esc(ago(c.at))}${c.hint&&c.kind!=="text"?" · "+esc(c.hint):""}</span>
  <button class="mb ${c.pinned?"on":""}" onclick="event.stopPropagation();clipPin(${c.id},${!c.pinned})" aria-label="${c.pinned?"Unpin":"Pin"}">${IC.pin}</button>
  <button class="mb" onclick="event.stopPropagation();clipDel(${c.id},this)" aria-label="Remove">${IC.del}</button></div></div>
  <button class="iconbtn" onclick="clipCopy(${i},this)" aria-label="Copy">${IC.copy}</button></div>`).join("")
  :`<div class="card"><div class="empty">${q||cKind?"Nothing matches.":"Nothing yet. Copy something on the laptop, or paste above to send it there."}</div></div>`;}
function clipCopy(i,el){const c=cItems[i];if(!c)return;copyText(c.text).then(()=>{el.innerHTML=IC.ok;el.classList.add("ok");setTimeout(()=>{el.innerHTML=IC.copy;el.classList.remove("ok")},1400)})}
async function clipPin(id,on){try{await api("/api/clip/pin",{method:"POST",headers:H({"Content-Type":"application/json"}),body:JSON.stringify({id,on})});loadClips(true)}catch(e){}}
async function clipDel(id,el){el.closest(".clip").style.opacity=".35";try{await api("/api/clip/remove",{method:"POST",headers:H({"Content-Type":"application/json"}),body:JSON.stringify({id})});loadClips(true)}catch(e){el.closest(".clip").style.opacity=""}}
$("c-form").onsubmit=async e=>{e.preventDefault();const t=$("c-new").value.trim();if(!t)return;
 try{await api("/api/clip",{method:"POST",headers:H({"Content-Type":"application/json"}),body:JSON.stringify({text:t})});$("c-new").value="";$("c-new").style.height="";$("c-new").blur();loadClips(true)}catch(e){}};
$("c-new").addEventListener("input",()=>{const a=$("c-new");a.style.height="auto";a.style.height=Math.min(140,a.scrollHeight)+"px"});
let cqT=null;$("c-q").addEventListener("input",()=>{clearTimeout(cqT);cqT=setTimeout(()=>loadClips(true),250)});
document.querySelectorAll("#c-kinds button").forEach(b=>b.onclick=()=>{cKind=b.dataset.k;document.querySelectorAll("#c-kinds button").forEach(x=>x.classList.toggle("on",x===b));loadClips(true)});

async function loadFiles(){if(!$("f-in").innerHTML)$("f-in").innerHTML='<div class="sk"></div><div class="sk" style="width:60%"></div>';
 let d;try{d=await api("/api/files")}catch(e){if(e.message!=="401")$("f-in").innerHTML='<div class="empty">Couldn’t reach the laptop.</div>';return}
 $("f-inn").textContent=d.to_phone.length?`${d.to_phone.length} item${d.to_phone.length===1?"":"s"}`:"";
 $("f-in").innerHTML=(d.to_phone.length?d.to_phone.map(it=>
  it.kind==="text"?`<div class="row" data-id="${it.id}"><div class="sq c-violet">${I.text}</div><div class="m"><div class="t">${esc(it.text)}</div><div class="d">Text · ${esc(it.when)}</div></div>
   <button class="btn ghost sm" onclick="copyText(${esc(JSON.stringify(it.text))}).then(()=>this.textContent='Copied')">Copy</button><button class="x" onclick="rm('${it.id}',this)" aria-label="Remove">${IC.del}</button></div>`
  :`<div class="row" data-id="${it.id}"><div class="sq c-sky">${I.file}</div><div class="m"><div class="t">${esc(it.name)}</div><div class="d">${fmtB(it.size)} · ${esc(it.when)}${it.got?" · saved":""}</div></div>
   <a class="btn sm" href="/outbox/${it.id}?d=${encodeURIComponent(PASS)}" download="${esc(it.name)}">Save</a><button class="x" onclick="rm('${it.id}',this)" aria-label="Remove">${IC.del}</button></div>`).join("")
  :'<div class="empty">Nothing yet. On the laptop: Hub › Devices › Send to phone, or right-click a file › Scripts › Send to iPhone.</div>');
 $("f-out").innerHTML=d.from_phone.length?d.from_phone.slice(0,15).map(f=>
  `<div class="row"><div class="sq c-green">${I.file}</div><div class="m"><div class="t">${esc(f.name)}</div><div class="d">${fmtB(f.size)} · ${esc(f.when)}</div></div></div>`).join(""):'<div class="empty">Nothing sent yet. They go to '+esc(d.folder)+'.</div>';
 markSeen(d.to_phone);}
async function rm(id,el){try{await api("/outbox/"+id+"/remove",{method:"POST"});el.closest(".row").remove()}catch(e){}}
$("pickbtn").onclick=()=>$("pick").click();
$("pick").onchange=async()=>{const fs=[...$("pick").files];$("pick").value="";for(const f of fs)await upload(f);loadFiles()};
function upload(f){return new Promise(done=>{const row=document.createElement("div");row.className="row";
 row.innerHTML=`<div class="sq c-violet">${I.dl}</div><div class="m"><div class="t"></div><div class="d"></div><div class="prog"><i></i></div></div>`;
 row.querySelector(".t").textContent=f.name;row.querySelector(".d").textContent=fmtB(f.size)+" · sending…";$("up").prepend(row);
 const x=new XMLHttpRequest();x.open("POST","/upload?name="+encodeURIComponent(f.name));x.setRequestHeader("X-Delilah-Device",PASS);
 x.setRequestHeader("Content-Type",f.type||"application/octet-stream");
 x.upload.onprogress=e=>{if(e.lengthComputable)row.querySelector(".prog i").style.width=(100*e.loaded/e.total)+"%"};
 x.onload=()=>{row.querySelector(".d").textContent=x.status===200?"On the laptop":(x.status===413?"Too big (4 GB at most)":x.status===507?"The laptop is out of space":"Didn’t send. Try again.");
  const p=row.querySelector(".prog");if(p)p.remove();done()};
 x.onerror=()=>{row.querySelector(".d").textContent="Can’t reach the laptop.";done()};x.send(f)})}

// ---------- badges
async function refreshBadges(p){try{p=p||await api("/api/planner");const u=p.counts.urgent;$("b-planner").textContent=u;$("b-planner").hidden=!u}catch(e){}
 try{const o=(await api("/outbox")).items||[];const n=o.filter(i=>!known.has(i.id)).length;$("b-files").textContent=n;$("b-files").hidden=!n||cur==="files"}catch(e){}}

// ---------- Ask
const speak=$("speak");speak.checked=localStorage.getItem("delilah_speak")==="1";
speak.onchange=()=>localStorage.setItem("delilah_speak",speak.checked?"1":"0");
$("askbtn").onclick=()=>{$("sheet").classList.add("on");setTimeout(()=>$("q").focus(),250)};
$("close").onclick=()=>$("sheet").classList.remove("on");
$("sheet").onclick=e=>{if(e.target.id==="sheet")$("sheet").classList.remove("on")};
function add(c,t){const d=document.createElement("div");d.className="msg "+c;d.textContent=t;$("log").appendChild(d);$("log").scrollTop=1e9;return d}
function note(t,open){add("n",t);if(open)$("sheet").classList.add("on")}
async function ask(text){if(!text)return;add("u",text);$("q").value="";const w=add("h","…");
 try{const j=await api("/ask",{method:"POST",headers:H({"Content-Type":"application/json"}),body:JSON.stringify({text})});
  w.textContent=j.reply||"Done.";if(speak.checked&&"speechSynthesis"in window)speechSynthesis.speak(new SpeechSynthesisUtterance(w.textContent));
  loaders[cur]()}catch(e){w.textContent=e.message==="401"?"This phone was signed out.":"Can’t reach the laptop. Is it on, on the same Wi-Fi?"}}
$("f").onsubmit=e=>{e.preventDefault();ask($("q").value.trim())};
document.querySelectorAll("#t-quick button").forEach(b=>b.onclick=()=>{$("sheet").classList.add("on");ask(b.dataset.q)});
document.querySelectorAll("#chips button").forEach(b=>b.onclick=()=>ask(b.dataset.q));

let rzT=null;addEventListener("resize",()=>{clearTimeout(rzT);rzT=setTimeout(redraw,200)});
setInterval(()=>{if(!document.hidden&&!$("sheet").classList.contains("on")){loaders[cur]();refreshBadges()}},60000);
document.addEventListener("visibilitychange",()=>{if(!document.hidden&&PASS){loaders[cur]();refreshBadges()}});
signIn();
</script>
</body></html>
"""
