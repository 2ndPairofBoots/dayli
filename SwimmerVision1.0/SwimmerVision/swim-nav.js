import "@fontsource/barlow/400.css";
import "@fontsource/barlow/500.css";
import "@fontsource/barlow/600.css";
import "@fontsource/barlow/700.css";
import "@fontsource/barlow-condensed/latin-600.css";
import "@fontsource/barlow-condensed/latin-700.css";
import "@fontsource/ibm-plex-mono/latin-500.css";
import "./workspace-theme.css";
import "./poolside.css";
import "./coach.css";
const routes=[["performance","Performance"],["atlas","Rankings"],["index","Video analysis"],["strokes","Stroke lab"],["technique","3D studio"]];
const page=location.pathname.split("/").at(-1).replace(".html","")||"index";
document.body.classList.add("view-"+page);
const bar=document.createElement("div");
bar.className="laneBar";
bar.innerHTML=`<a href="/performance.html" class="clubmark" aria-label="SwimmerVision home">
<svg viewBox="0 0 54 34" width="48" height="30" aria-hidden="true"><path fill="#f85428" d="M13 1H51L46 8H8Z"/><path fill="currentColor" d="M12 13H37L32 20H7ZM5 25H47L42 32H0Z"/></svg>
SwimmerVision</a><div role="navigation" aria-label="Workspace">${routes.map(([key,title])=>`<a href="${key==="index"?"/":"/"+key+".html"}" ${page===key?'aria-current="page"':''} aria-label="${title}"><span>${title}</span><span class="compact">${({index:"Video",technique:"3D",strokes:"Strokes"})[key]||title}</span></a>`).join("")}</div>`;
document.body.prepend(bar);
for (const button of document.querySelectorAll('button[data-tab]')) {
  button.setAttribute('aria-controls',button.dataset.tab)
}
for (const button of document.querySelectorAll('button[title]:not([aria-label])')) {
  if (!button.textContent.trim()) button.setAttribute('aria-label',button.title)
}
const main = document.querySelector("main");
if (main) {
  main.id ||= "main-content";
  main.tabIndex = -1;
  const skip = document.createElement("a");
  skip.className = "skipLink";
  skip.href = "#" + main.id;
  skip.textContent = "Skip to content";
  document.body.prepend(skip);
}
const active=bar.querySelector('[aria-current]');
if(active)active.parentElement.scrollLeft=Math.max(0,active.offsetLeft-30);
