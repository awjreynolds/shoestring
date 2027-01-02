const readyAt = performance.now() + 1000;
const heading = document.querySelector('h1');
heading.focus({preventScroll: true});
const view = zoomable(document.querySelector('#zoom'));

for (const img of document.querySelectorAll('.picture img')) {
  img.onerror = () => {
    const button = img.parentElement;
    button.disabled = true;
    button.textContent = 'Picture unavailable · ' + img.alt;
  };
  if (img.complete && !img.naturalWidth) img.onerror();
}

for (const button of document.querySelectorAll('[data-open]')) {
  button.addEventListener('click', () => {
    const dialog = document.getElementById(button.dataset.open);
    if (dialog.id === 'zoom') {
      const picture = dialog.querySelector('img');
      picture.onload = () => view.fit();
      picture.src = button.querySelector('img').src;
      picture.alt = button.querySelector('img').alt;
      dialog.querySelector('h2').textContent = button.querySelector('img').alt;
    }
    dialog.showModal();
    if (dialog.id === 'zoom') view.fit();
    dialog.querySelector('textarea')?.focus();
  });
}
for (const dialog of document.querySelectorAll('dialog')) {
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
}

async function discuss() {
  const context = document.querySelector('#context');
  const result = document.querySelector('#copied');
  const paste = 'Paste in ' + context.dataset.session + '.';
  try {
    await navigator.clipboard.writeText(context.textContent);
    result.textContent = 'Copied. ' + paste;
  } catch {
    result.textContent = 'Copy these words by hand. ' + paste;
    const words = document.createElement('p');
    words.textContent = context.textContent;
    result.append(words);
  }
  result.hidden = false;
  result.scrollIntoView({block: 'nearest'});
}

document.addEventListener('keydown', event => {
  if (event.altKey || event.metaKey || event.ctrlKey || event.isComposing || event.repeat) return;
  const modal = document.querySelector('dialog[open]');
  if (modal && (event.key !== 'Enter' || event.shiftKey || event.target.closest('button'))) return;
  if (!modal && event.key.length !== 1) return;
  const key = modal ? 'Enter' : event.key.toUpperCase();
  const button = [...(modal || document).querySelectorAll('[aria-keyshortcuts]')]
    .find(el => el.getAttribute('aria-keyshortcuts') === key);
  if (button) {
    event.preventDefault();
    button.click();
  }
});


// The picture moves under the fingers: drag, pinch, double tap, wheel, arrow keys.
function zoomable(zoom) {
  if (!zoom) return null;
  const stage = zoom.querySelector('#stage');
  const picture = stage.querySelector('img');
  const enlarge = zoom.querySelector('#enlarge');
  const fingers = new Map();
  let scale = 1, least = 1, x = 0, y = 0, lastTap = {time: 0, x: 0, y: 0}, moved = false;

  function place() {
    const keep = (at, size, room) => size < room ? (room - size) / 2 : Math.min(0, Math.max(room - size, at));
    x = keep(x, picture.naturalWidth * scale, stage.clientWidth);
    y = keep(y, picture.naturalHeight * scale, stage.clientHeight);
    picture.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
    enlarge.textContent = scale > least * 1.01 ? 'Show all' : 'Enlarge';
  }
  function resize(next, atX, atY) {
    next = Math.min(Math.max(next, least), Math.max(1.5, least * 3));
    x = atX - (atX - x) * next / scale;
    y = atY - (atY - y) * next / scale;
    scale = next;
    place();
  }
  function fit() {
    if (!picture.naturalWidth || !stage.clientWidth) return;
    least = Math.min(stage.clientWidth / picture.naturalWidth, stage.clientHeight / picture.naturalHeight);
    scale = least;
    x = y = 0;
    place();
  }
  function toggle(atX, atY) {
    if (scale > least * 1.01) fit();
    else resize(least * 3, atX, atY);
  }
  const spot = event => {
    const edge = stage.getBoundingClientRect();
    return {x: event.clientX - edge.left, y: event.clientY - edge.top};
  };
  const grip = () => {
    const [a, b = a] = [...fingers.values()];
    return {x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, apart: Math.hypot(a.x - b.x, a.y - b.y)};
  };

  stage.addEventListener('pointerdown', event => {
    stage.setPointerCapture(event.pointerId);
    fingers.set(event.pointerId, spot(event));
    moved = fingers.size > 1;
  });
  stage.addEventListener('pointermove', event => {
    if (!fingers.has(event.pointerId)) return;
    const before = grip();
    fingers.set(event.pointerId, spot(event));
    const after = grip();
    if (Math.hypot(after.x - lastTap.x, after.y - lastTap.y) > 25) lastTap.time = 0;
    if (Math.hypot(after.x - before.x, after.y - before.y) > 3) moved = true;
    x += after.x - before.x;
    y += after.y - before.y;
    if (before.apart && after.apart) resize(scale * after.apart / before.apart, after.x, after.y);
    else place();
  });
  function lift(event) {
    if (!fingers.delete(event.pointerId) || fingers.size || moved || event.type !== 'pointerup') return;
    const at = spot(event);
    if (lastTap.time && event.timeStamp - lastTap.time < 350 && Math.hypot(at.x-lastTap.x, at.y-lastTap.y) < 25) {
      toggle(at.x, at.y);
      lastTap = {time: 0, x: 0, y: 0};
    } else lastTap = {time: event.timeStamp, ...at};
  }
  stage.addEventListener('pointerup', lift);
  stage.addEventListener('pointercancel', lift);
  stage.addEventListener('wheel', event => {
    event.preventDefault();
    const at = spot(event);
    resize(scale * Math.exp(-event.deltaY / (event.ctrlKey ? 100 : 400)), at.x, at.y);
  }, {passive: false});
  const directions = {ArrowLeft: [80, 0], ArrowRight: [-80, 0], ArrowUp: [0, 80], ArrowDown: [0, -80]};
  zoom.addEventListener('keydown', event => {
    if (!Object.hasOwn(directions, event.key)) return;
    event.preventDefault();
    x += directions[event.key][0];
    y += directions[event.key][1];
    place();
  });
  enlarge.onclick = () => toggle(stage.clientWidth / 2, stage.clientHeight / 3);
  addEventListener('resize', fit);
  return {fit};
}

const {known, run, id: reading} = document.body.dataset;
const token = document.querySelector('meta[name="csrf-token"]').content;
const before = JSON.parse(known);
const news = document.querySelector('#news');
const field = document.querySelector('#reply');
let sending = false;
function tell(message, focus = reading) {
  const link = news.querySelector('a');
  link.textContent = message;
  link.href = focus ? '/?' + new URLSearchParams({focus, all: 1}) : '/';
  link.target = field?.value ? '_blank' : '_self';
  news.hidden = !message;
  const modal = document.querySelector('dialog[open]');
  if (modal && news.parentElement !== modal) {
    modal.prepend(news);
    modal.onclose = () => document.body.prepend(news);
  }
}

for (const button of document.querySelectorAll('[data-verb]')) button.onclick = async () => {
  const {verb} = button.dataset;
  if (verb === 'copy') return discuss();
  if (sending || (verb !== 'undo' && performance.now() < readyAt)) return;
  const {id, rev} = (button.closest('li') || document.body).dataset;
  const words = verb === 'talk' ? field.value : button.value;
  sending = true;
  try {
    const response = await fetch('/', {
      method: 'POST', body: new URLSearchParams({token, id, rev, verb, words})
    });
    if (!response.ok) {
      tell(response.status === 403 ? 'This page is old. Reload' : await response.text(), id);
      sending = false;
      return;
    }
    const query = new URLSearchParams(location.search);
    query.delete('focus');
    query.delete('saved');
    if (verb === 'answer') query.set('saved', id);
    if (verb === 'undo' || verb === 'talk') {
      query.delete('project');
      query.set('focus', id);
      query.set('all', 1);
    }
    location.replace('/?' + query);
  } catch {
    sending = false;
    tell('No reply from HotL. Check the record before you try again.');
  }
};

async function look() {
  if (document.hidden || sending) return;
  try {
    const response = await fetch('/state', {signal: AbortSignal.timeout(4000)});
    if (!response.ok) return tell('HotL cannot read the questions. Reload');
    const state = await response.json();
    if (sending) return;
    if (state.run !== run) return tell('This page is old. Reload');
    const fresh = Object.keys(state.known).filter(id => !Object.hasOwn(before, id));
    const rows = [...document.querySelectorAll('li[data-id]')];
    let changed = rows.length !== state.answers.length;
    for (const item of rows) {
      const row = state.answers.find(r => r.id === item.dataset.id && String(r.rev) === item.dataset.rev);
      if (!row || !row.undo) item.querySelector('button')?.remove();
      const label = item.querySelector('span');
      const next = row?.state || 'This answer no longer counts';
      if (label.textContent !== next) {
        label.textContent = next;
        changed = true;
      }
    }
    const undo = document.querySelector('[data-verb="undo"]');
    if (undo && !document.querySelector('[aria-keyshortcuts="U"]')) {
      undo.setAttribute('aria-keyshortcuts', 'U');
      undo.appendChild(document.createElement('kbd')).textContent = 'U';
    }
    if (!reading && (fresh.length || changed)) return location.reload();
    if (reading && !Object.hasOwn(state.known, reading)) return tell('Answered or closed elsewhere. Continue', '');
    if (state.known[reading] !== before[reading]) return tell('This question changed. Reload');
    if (reading && JSON.stringify(state.comments[reading]) !== JSON.stringify(JSON.parse(document.body.dataset.comments))) {
      return tell('The comments changed. Reload');
    }
    if (fresh.length) return tell('New question. Open', fresh[0]);
    if (JSON.stringify(state.known) !== known) {
      return tell('Other questions changed. Reload');
    }
    if (news.textContent.includes('Still trying') || news.textContent.includes('cannot read')) tell('');
  } catch {
    tell('HotL does not answer. Still trying.');
  }
}
setInterval(look, 5000);
document.addEventListener('visibilitychange', look);
