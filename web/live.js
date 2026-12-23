// The order stream stays open while the demo switches roles.
let trackedId, streamController, lastState;
function customerHeaders() {
  return {Authorization:'Bearer ' + accounts.customers[0].token};
}
function follow(id) {
  if (id === trackedId) return;
  trackedId = id;
  streamController?.abort();
  streamController = new AbortController();
  lastState = null;
  find('live').hidden = false;
  find('connection').textContent = 'Connecting';
  find('trackingTitle').textContent = 'Delivery #' + id.slice(0,8);
  find('answer').textContent = '';
  find('question').value = '';
  find('eta').textContent = 'Updating…';
  find('lastPing').textContent = '';
  find('timeline').replaceChildren();
  find('street').style.visibility = 'hidden';
  if (navigator.onLine) subscribe(id,streamController.signal);
  else disconnected('Reconnecting…');
}

// Some browsers keep an existing SSE socket open after reporting offline.
window.addEventListener('offline', () => {
  if (!trackedId || ['DELIVERED','CANCELLED'].includes(lastState?.status)) return;
  streamController.abort();
  disconnected('Reconnecting…');
});
window.addEventListener('online', () => {
  if (!trackedId || ['DELIVERED','CANCELLED'].includes(lastState?.status)) return;
  streamController.abort();
  streamController = new AbortController();
  subscribe(trackedId,streamController.signal);
});

function disconnected(message) {
  find('connection').textContent = message;
  find('eta').textContent = 'Live estimate unavailable';
  find('lastPing').textContent = '';
  find('timeline').replaceChildren();
  find('street').style.visibility = 'hidden';
  find('riderPin').hidden = true;
  lastState = null;
  questionNumber++;
  find('answer').textContent = '';
}

// Reset the timeout on every frame, including the server's 10-second heartbeats.
async function readFrame(reader) {
  const timeout = setTimeout(() => reader.cancel().catch(() => {}), 25000);
  try {
    return await reader.read();
  } finally {
    clearTimeout(timeout);
  }
}

async function subscribe(id,signal) {
  while (!signal.aborted) {
    try {
      const response = await fetch('/api/orders/' + id + '/track',{headers:customerHeaders(),signal});
      if (signal.aborted) return;
      if ([401,403,404].includes(response.status)) {
        disconnected('Tracking unavailable');
        return;
      }
      if (!response.ok) throw new Error('Stream unavailable');
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = '', sequence = 0;
      while (!signal.aborted) {
        const {value,done} = await readFrame(reader);
        if (done) break;
        buffer += value;
        const frames = buffer.split('\n\n');
        buffer = frames.pop();
        for (const frame of frames) {
          const data = frame.split('\n').find(line => line.startsWith('data:'));
          if (!data || signal.aborted) continue;
          const state = JSON.parse(data.slice(5));
          if (state.order_id !== id || state.sequence <= sequence) continue;
          sequence = state.sequence;
          if (lastState && (lastState.status !== state.status || lastState.paid !== state.paid ||
              lastState.rider_id !== state.rider_id || lastState.stale !== state.stale)) {
            questionNumber++;
            find('answer').textContent = '';
          }
          lastState = state;
          renderTracking(state);
          if (['DELIVERED','CANCELLED'].includes(state.status)) return;
        }
      }
    } catch (error) {
      if (signal.aborted) return;
    }
    if (signal.aborted) return;
    disconnected('Reconnecting…');
    await new Promise(resolve => setTimeout(resolve,1500));
  }
}

function estimateLabel(state) {
  if (state.status === 'DELIVERED') return 'Delivered';
  if (state.status === 'CANCELLED') return 'Cancelled';
  if (state.status === 'PLACED') return state.paid ? 'Awaiting restaurant' : 'Awaiting payment';
  if (state.status === 'ACCEPTED') return 'Preparing your order';
  if (!state.rider_id) return 'Waiting for rider';
  if (state.stale) return 'GPS unavailable';
  if (state.eta_minutes == null) return 'Estimate unavailable';
  return state.eta_minutes === 0 ? 'Arriving now' : 'About ' + state.eta_minutes + ' min';
}

function renderTracking(state) {
  const terminal = ['DELIVERED','CANCELLED'].includes(state.status);
  find('connection').textContent = terminal ? 'Closed' : state.stale ? 'GPS stale' : 'Live';
  find('eta').textContent = estimateLabel(state);
  find('lastPing').textContent = state.last_seen ?
    'Last rider ping · ' + new Date(state.last_seen).toLocaleTimeString() : state.status === 'CANCELLED' ? (state.paid ? 'Refund pending' : 'No payment taken') :
    state.paid ? 'Payment confirmed' : 'Payment pending';
  const stages = ['PLACED','ACCEPTED','READY','PICKED_UP','DELIVERED'];
  if (state.status === 'CANCELLED') stages.splice(1,4,'CANCELLED');
  find('timeline').replaceChildren(...stages.map((stage,i) => {
    const li = document.createElement('li');
    li.textContent = stage.replace('_',' ').toLowerCase();
    li.textContent = li.textContent[0].toUpperCase()+li.textContent.slice(1);
    if (i <= stages.indexOf(state.status)) li.className = 'done';
    return li;
  }));
  drawMap(state);
}

// Project geographic coordinates to standard 256-pixel Web Mercator map tiles.
function project(point,z) {
  const scale = 256 * 2**z;
  const lat = Math.max(-85,Math.min(85,point.lat))*Math.PI/180;
  return [scale*(point.lng+180)/360,scale*(1-Math.asinh(Math.tan(lat))/Math.PI)/2];
}
function drawMap(state) {
  const area = find('street');
  const w = area.clientWidth, h = area.clientHeight;
  if (!w || !h) return;
  area.style.visibility = 'visible';
  const markers = {pickupPin:state.pickup,homePin:state.dropoff,riderPin:state.location};
  let z = 16, left, top;
  for (;z>=0;z--) {
    const points = Object.values(markers).filter(Boolean).map(point=>project(point,z));
    const xs = points.map(p=>p[0]), ys = points.map(p=>p[1]);
    left = Math.round((Math.max(...xs)+Math.min(...xs)-w)/2);
    top = Math.round((Math.max(...ys)+Math.min(...ys)-h)/2);
    if (Math.max(...xs)-Math.min(...xs)<w-110 && Math.max(...ys)-Math.min(...ys)<h-110) break;
  }
  const tiles = find('tiles');
  const keep = new Set();
  for (let x=Math.floor(left/256);x*256<left+w;x++) {
    for (let y=Math.floor(top/256);y*256<top+h;y++) {
      if (x<0 || y<0 || x>=2**z || y>=2**z) continue;
      const key = 'tile-'+z+'-'+x+'-'+y;
      keep.add(key);
      let img = find(key);
      if (!img) {
        img = document.createElement('img');
        img.id = key;
        img.alt = '';
        img.onerror = () => {
          img.hidden = true;
          find('mapNote').textContent = 'Street tiles unavailable · Pins still show GPS positions.';
        };
        img.src = 'https://tile.openstreetmap.org/'+z+'/'+x+'/'+y+'.png';
        tiles.append(img);
      }
      img.style.left = (x*256-left)+'px';
      img.style.top = (y*256-top)+'px';
    }
  }
  for (const img of [...tiles.children]) if (!keep.has(img.id)) img.remove();
  const path = [];
  for (const [name,point] of Object.entries(markers)) {
    const pin = find(name);
    pin.hidden = !point;
    if (!point) continue;
    const [x,y] = project(point,z);
    pin.style.left = x-left+'px';
    pin.style.top = y-top+'px';
    const pair = [x-left,y-top].join(',');
    if (name === 'riderPin') path.unshift(pair);
    else if (name !== 'pickupPin' || state.status !== 'PICKED_UP') path.push(pair);
  }
  const route = document.createElementNS('http://www.w3.org/2000/svg','polyline');
  route.setAttribute('points',path.join(' '));
  route.setAttribute('fill','none');
  route.setAttribute('stroke','#cc392d');
  route.setAttribute('stroke-width','3');
  route.setAttribute('stroke-dasharray','6 5');
  find('line').replaceChildren(route);
}
window.addEventListener('resize',()=>{ if (lastState) drawMap(lastState); });

for (const prompt of document.querySelectorAll('.prompts button')) {
  prompt.onclick = () => {
    find('question').value = prompt.textContent;
    find('support').requestSubmit();
  };
}
let questionNumber=0;
find('support').onsubmit = async event => {
  event.preventDefault();
  const id = trackedId, ticket = ++questionNumber;
  find('answer').textContent = 'Checking your order…';
  try {
    const result = await api('/api/support/ask',{method:'POST',
      headers:{...customerHeaders(),'Content-Type':'application/json'},
      body:JSON.stringify({order_id:id,question:find('question').value})});
    if (ticket === questionNumber && id === trackedId) find('answer').textContent = result.answer;
  } catch (error) {
    if (ticket === questionNumber && id === trackedId) find('answer').textContent = error.message;
  }
};

find('adminForm').onsubmit = async event => {
  event.preventDefault();
  const headers = {Authorization:'Bearer '+find('adminToken').value.trim()};
  find('adminToken').value = '';
  find('metrics').replaceChildren();
  try {
    const [summary,queue] = await Promise.all(['/api/admin/analytics','/api/admin/dispatch'].map(url=>api(url,{headers})));
    const values = {'Active orders':summary.active_orders,'Online riders':summary.online,
      'Available riders':summary.available,'Awaiting assignment':queue.unassigned,
      'Oldest waiting':Math.round(queue.oldest_ready_seconds)+' s',
      'First offer · p95':queue.first_offer_p95_seconds == null ? '—' : queue.first_offer_p95_seconds.toFixed(2)+' s'};
    for (const [stage,n] of Object.entries(summary.stages)) values['Stage · '+stage.replaceAll('_',' ')]=n;
    for (const [code,n] of Object.entries(summary.delay_reasons)) values['Reason · '+code.replaceAll('_',' ')]=n;
    for (const [label,value] of Object.entries(values)) {
      const card = document.createElement('section');
      const title = document.createElement('p'), count = document.createElement('strong');
      title.textContent = label;
      count.textContent = value;
      card.append(title,count);
      find('metrics').append(card);
    }
    find('adminNotice').textContent = 'Snapshot · '+new Date().toLocaleTimeString();
  } catch (error) {
    find('adminNotice').textContent = error.message;
  }
};
