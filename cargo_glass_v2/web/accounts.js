'use strict';

let directory = [];
const createForm = document.getElementById('createAccount');
const editForm = document.getElementById('editAccount');
const panel = document.getElementById('accounts');

function resetAccounts() {
    directory = [];
    panel.hidden = true;
    panel.open = false;
    createForm.reset();
    editForm.elements.account.replaceChildren();
}

function selectAccount() {
    const account = directory.find(item => item.name === editForm.elements.account.value);
    if (account) {
        editForm.elements.role.value = account.role;
        editForm.elements.enabled.value = String(account.enabled);
    }
}

async function showAccounts(role) {
    if (role !== 'admin') return resetAccounts();
    const data = await api('/team/api/accounts');
    directory = data.accounts;
    const selected = editForm.elements.account.value;
    for (const form of [createForm, editForm]) {
        form.elements.role.replaceChildren(...['annotator', 'reviewer', 'admin'].map(r => new Option(roles[r], r)));
    }
    editForm.elements.account.replaceChildren(...directory.map(a => new Option(a.name, a.name)));
    if (directory.some(a => a.name === selected)) editForm.elements.account.value = selected;
    selectAccount();
    panel.hidden = false;
}

editForm.elements.account.onchange = selectAccount;
for (const form of [createForm, editForm]) {
    form.onsubmit = async event => {
        event.preventDefault();
        const fields = form.elements;
        const name = fields.account.value;
        const action = form === createForm ? 'create' : 'update';
        const details = action === 'create'
            ? {password: fields.secret.value}
            : {enabled: fields.enabled.value === '1', revision: directory.find(a => a.name === name).revision};
        const button = form.querySelector('button');
        button.disabled = true;
        try {
            await api('/team/api/accounts', {action, name, role: fields.role.value, ...details});
            if (action === 'create') createForm.reset();
            await list();
            text('msg', '账号权限已保存');
        } catch (err) {
            text('msg', err.message);
        } finally {
            button.disabled = false;
        }
    };
}
