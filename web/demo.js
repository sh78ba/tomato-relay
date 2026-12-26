const find = id => document.getElementById(id);
const icons = {
  Customer: 'M4 8h16l1 13H3L4 8ZM8 9V6a4 4 0 0 1 8 0v3',
  Restaurant: 'M4 11v10h16V11M2 9l3-6h14l3 6q-2 5-5 1-3 4-5 0-3 4-5 0-3 4-5-1ZM9 21v-6h6v6',
  Rider: 'M6 16a3 3 0 1 0 0 .1M21 16a3 3 0 1 0 0 .1M3 16h10l4-8h-3m3 0 1 8M2 10h8l2 6M3 6h5'
};
let accounts = {};
let generation = 0;

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw Object.assign(new Error(body.error.message), {status: response.status});
  return body;
}

function draw(active) {
  find('cards').replaceChildren();
  for (const [title, path] of Object.entries(icons)) {
    const role = title.toLowerCase();
    const account = accounts[role + 's']?.[0];
    const button = document.createElement('button');
    button.className = 'role' + (active === role ? ' active' : '');
    button.disabled = !account;
    button.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="${path}"/></svg><div>${title}<small>${active === role ? 'Verified' : account ? 'Check access' : 'Inactive'}</small></div><span>↗</span>`;
    button.onclick = async () => {
      const turn = ++generation;
      clearInterval(riderRefresh);
      clearInterval(countdown);
      find('workspace').hidden = true;
      try {
        const profile = await api('/api/actors/' + role + '/' + account.id, {
          headers: {Authorization: 'Bearer ' + account.token}
        });
        if (turn !== generation) return;
        draw(profile.role);
        find('notice').textContent = title + ' verified · ' + profile.id;
        openWorkspace(profile.role, account, turn);
      } catch (error) {
        if (turn === generation) find('notice').textContent = error.message;
      }
    };
    find('cards').append(button);
  }
}

find('start').onclick = async () => {
  find('start').disabled = true;
  try {
    accounts = await api('/api/demo/actors', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({riders:1,restaurants:1,customers:1,near:{lat:12.97,lng:77.59},rider_capacity:2})
    });
    startGPS();
    draw();
    find('start').textContent = 'Demo active';
    find('cards').firstChild.click();
    find('cards').scrollIntoView({behavior:'smooth'});
    find('reset').hidden = false;
    find('notice').textContent = 'Choose a demo account to verify access.';
  } catch (error) {
    find('notice').textContent = error.message;
    find('start').disabled = false;
  }
};
find('reset').onclick = () => location.reload();
draw();
api('/ready').then(() => {
  find('health').textContent = 'Online';
  find('health').className = 'up';
}).catch(() => find('health').textContent = 'Offline');

let pendingCheckout;
const destinations = {
  home: {lat:12.978, lng:77.64},
  work: {lat:12.974, lng:77.609}
};
const price = () => Number(find('quantity').value) * 250;
find('quantity').onchange = () => {
  find('place').textContent = 'Place order · ₹' + price();
};

function openWorkspace(role, account, turn) {
  find('gps').hidden = role !== 'rider';
  if (role === 'rider') return riderWorkspace(account, turn);
  const customer = role === 'customer';
  find('workspace').hidden = false;
  find('title').textContent = customer ? 'Your orders' : 'Kitchen queue';
  find('checkout').hidden = !customer;
  find('feedback').textContent = '';
  find('orders').replaceChildren();
  const headers = {Authorization: 'Bearer ' + account.token};
  let busy = false;

  async function run(action) {
    if (busy || turn !== generation) return;
    busy = true;
    const controls = find('workspace').querySelectorAll('button,select');
    controls.forEach(control => control.disabled = true);
    find('feedback').textContent = 'Updating…';
    try {
      if (action) await action();
      const orders = await api('/api/orders', {headers});
      if (turn !== generation) return;
      find('feedback').textContent = orders.length ? '' : 'No orders yet.';
      find('orders').replaceChildren(...orders.map(orderCard));
      if (customer && orders.length && !trackedId) follow(orders[0].id);
    } catch (error) {
      if (turn === generation) find('feedback').textContent = error.message + ' · Refresh to check the latest status.';
    } finally {
      busy = false;
      if (turn === generation) controls.forEach(control => control.disabled = false);
    }
  }

  function orderCard(order) {
    const card = document.createElement('article');
    const info = document.createElement('div');
    const title = document.createElement('strong');
    title.textContent = '#' + order.id.slice(0,8) + ' · ₹' + (order.total/100).toFixed(2);
    const status = document.createElement('p');
    const payment = order.refund_pending ? 'Refund pending' : order.paid_at ? 'Paid' : 'Unpaid';
    status.textContent = order.status.replace('_',' ') + ' · ' + payment;
    info.append(title,status);
    card.append(info);
    if (customer) {
      const track = document.createElement('button');
      track.textContent = 'Track';
      track.onclick = () => {
        follow(order.id);
        find('live').scrollIntoView({behavior:'smooth'});
      };
      card.append(track);
    }
    function action(label, target) {
      const button = document.createElement('button');
      button.textContent = label;
      if (target === 'CANCELLED') button.className = 'cancel';
      const path = target ? '/api/orders/' + order.id + '/status' : '/api/eval/orders/' + order.id + '/pay';
      button.onclick = () => run(() => api(path, {
        method:'POST', headers:{...headers,'Content-Type':'application/json'},
        body:target ? JSON.stringify({status:target}) : undefined
      }));
      card.append(button);
    }
    if (order.status === 'PLACED') {
      if (customer && !order.paid_at) action('Simulate payment');
      if (!customer && order.paid_at) action('Accept order','ACCEPTED');
    }
    if (!customer && order.status === 'ACCEPTED') action('Mark ready','READY');
    if (order.status === 'PLACED' || (!customer && ['ACCEPTED','READY'].includes(order.status))) {
      action('Cancel','CANCELLED');
    }
    return card;
  }

  find('reload').onclick = () => run();
  find('checkout').onsubmit = event => {
    event.preventDefault();
    const body = JSON.stringify({
      restaurant_id: accounts.restaurants[0].id,
      total: price()*100,
      dropoff: destinations[find('destination').value]
    });
    if (pendingCheckout?.body !== body) pendingCheckout = {body, key:crypto.randomUUID()};
    const attempt = pendingCheckout;
    run(async () => {
      const created = await api('/api/orders', {method:'POST',body,headers:{
        ...headers,'Content-Type':'application/json','Idempotency-Key':attempt.key
      }});
      if (pendingCheckout === attempt) pendingCheckout = undefined;
      follow(created.id);
    });
  };
  find('workspace').querySelectorAll('button,select').forEach(control => control.disabled = false);
  run();
}

// Simulated rider location continues across role switches in this tab.
let gpsTimer, riderRefresh, countdown;
let point = {lat:12.971, lng:77.591};
let destination = {lat:12.97, lng:77.59};
async function ping() {
  const rider = accounts.riders[0];
  for (const axis of ['lat','lng']) {
    point[axis] += (destination[axis] - point[axis]) * .18;
  }
  try {
    const data = await api('/api/riders/' + rider.id + '/location', {
      method:'POST', headers:{Authorization:'Bearer ' + rider.token,'Content-Type':'application/json'},
      body:JSON.stringify(point)
    });
    find('position').textContent = 'Simulated GPS · ' + data.lat.toFixed(5) + ', ' + data.lng.toFixed(5);
  } catch (error) {
    find('position').textContent = error.message;
  }
}
function startGPS() {
  ping();
  gpsTimer = setInterval(ping,5000);
  find('toggleGPS').textContent = 'Pause simulated GPS';
}
find('toggleGPS').onclick = () => {
  if (!gpsTimer) return startGPS();
  clearInterval(gpsTimer);
  gpsTimer = null;
  find('toggleGPS').textContent = 'Resume simulated GPS';
  find('position').textContent = 'Paused · Offline after 60 seconds without a ping';
};

function riderWorkspace(account, turn) {
  find('workspace').hidden = false;
  find('checkout').hidden = true;
  find('title').textContent = 'Rider dashboard';
  find('orders').replaceChildren();
  find('feedback').textContent = '';
  find('reload').disabled = false;
  find('toggleGPS').disabled = false;
  const base = '/api/riders/' + account.id;
  const headers = {Authorization:'Bearer ' + account.token};
  let activeRequest = null;
  let serverOffset = 0;
  let message = '';
  function tick() {
    for (const timer of document.querySelectorAll('[data-expiry]')) {
      const seconds = Math.ceil((Number(timer.dataset.expiry)-Date.now()-serverOffset)/1000);
      timer.textContent = seconds > 0 ? 'Offer expires in ' + seconds + 's' : 'Expired';
      if (seconds <= 0) timer.closest('article').querySelector('button').disabled = true;
    }
  }
  function card(item) {
    const offer = Boolean(item.offer_id);
    const id = item.order_id || item.id;
    const pickup = item.status === 'READY';
    const row = document.createElement('article');
    const info = document.createElement('div');
    const name = document.createElement('strong');
    name.textContent = (offer ? (item.surge ? 'Surge offer' : 'New offer') : item.stop_number ? 'Route stop '+item.stop_number : 'Delivery') + ' · #' + id.slice(0,8);
    const detail = document.createElement('p');
    if (offer) detail.dataset.expiry = Date.parse(item.expires_at);
    else detail.textContent = pickup ? 'Collect from Tomato Kitchen' :
      'Drop-off · ' + item.dropoff.lat + ', ' + item.dropoff.lng;
    info.append(name,detail);
    const button = document.createElement('button');
    button.textContent = offer ? 'Accept offer' : pickup ? 'Confirm pickup' : 'Mark delivered';
    button.onclick = () => update(async () => {
      const url = offer ? base + '/offers/' + item.offer_id + '/accept' : '/api/orders/' + id + '/status';
      await api(url,{method:'POST',headers:{...headers,'Content-Type':'application/json'},
        body:offer ? undefined : JSON.stringify({status:pickup ? 'PICKED_UP' : 'DELIVERED'})});
      message = offer ? 'Offer accepted.' : pickup ? 'Order picked up.' : 'Delivery complete.';
    });
    row.append(info,button);
    return row;
  }
  async function update(action) {
    // A rider click supersedes an old poll. Never overlap two mutations.
    if (turn !== generation || (activeRequest && (!action || activeRequest.action))) return;
    const request = {action};
    activeRequest = request;
    if (action) find('feedback').textContent = 'Updating…';
    try {
      if (action) await action();
      const state = await api(base + '/dashboard',{headers});
      if (turn !== generation || activeRequest !== request) return;
      for (const stop of state.route) {
        const order = state.orders.find(o => o.id === stop.order_id);
        if (order) order.stop_number = stop.stop_number;
      }
      destination = state.orders.find(order => order.status === 'PICKED_UP')?.dropoff || {lat:12.97,lng:77.59};
      serverOffset = Date.parse(state.server_time)-Date.now();
      find('availability').textContent = (state.online ? 'Online' : 'Offline') + ' · ' +
        state.orders.length + '/' + state.capacity + ' active · ' + state.offers.length + ' reserved';
      const rows = [...state.offers,...state.orders];
      find('orders').replaceChildren(...rows.map(card));
      find('feedback').textContent = message || (rows.length ? '' : 'Waiting for a ready order.');
      tick();
    } catch (error) {
      if (turn === generation && activeRequest === request) find('feedback').textContent = error.message;
    } finally {
      if (activeRequest === request) activeRequest = null;
    }
  }
  find('reload').onclick = () => update();
  riderRefresh = setInterval(update,2000);
  countdown = setInterval(tick,250);
  update();
}
