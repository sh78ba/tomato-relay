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
    accounts = await api('/api/eval/actors', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({riders:1,restaurants:1,customers:1,near:{lat:12.97,lng:77.59},rider_capacity:2})
    });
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
  if (role === 'rider') return;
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
      await api('/api/orders', {method:'POST',body,headers:{
        ...headers,'Content-Type':'application/json','Idempotency-Key':attempt.key
      }});
      if (pendingCheckout === attempt) pendingCheckout = undefined;
    });
  };
  find('workspace').querySelectorAll('button,select').forEach(control => control.disabled = false);
  run();
}
