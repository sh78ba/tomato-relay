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
  if (!response.ok) throw new Error(body.error.message);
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
      try {
        const profile = await api('/api/actors/' + role + '/' + account.id, {
          headers: {Authorization: 'Bearer ' + account.token}
        });
        if (turn !== generation) return;
        draw(profile.role);
        find('notice').textContent = title + ' verified · ' + profile.id;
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
