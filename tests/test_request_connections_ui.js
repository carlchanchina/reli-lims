const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const LIST_JS = 'reli_lims/reli_lims/doctype/test_request/test_request_list.js';
const FORM_JS = 'reli_lims/reli_lims/doctype/test_request/test_request.js';

function list_settings() {
    const settings = {};
    const frappe = {
        listview_settings: settings,
        utils: {escape_html: value => value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')},
    };
    vm.runInNewContext(fs.readFileSync(LIST_JS, 'utf8'), {frappe, __: text => text});
    return settings['Test Request'];
}

function form(doc, can_read) {
    const registrations = [];
    const buttons = new Map();
    const frappe = {
        user_roles: ['Lab Engineer'],
        model: {can_read: doctype => can_read.includes(doctype)},
        ui: {form: {on: (...args) => registrations.push(args)}},
        set_route() {},
        msgprint() {},
        datetime: {get_today: () => '2026-12-06'},
        utils: {escape_html: value => value},
    };
    vm.runInNewContext(fs.readFileSync(FORM_JS, 'utf8'), {frappe, __: text => text});
    const handlers = registrations.find(([dt]) => dt === 'Test Request')[1];
    const grid = {update_docfield_property() {}};
    const frm = {
        doc: Object.assign({doctype: 'Test Request', name: 'REQ-00001', docstatus: 0}, doc),
        is_new: () => true,
        is_dirty: () => false,
        fields_dict: {photos: {grid}, sample_assignments: {grid}},
        events: handlers,
        add_custom_button(label, callback) {
            buttons.set(label, callback);
            return {addClass() {}};
        },
    };
    handlers.refresh(frm);
    return buttons;
}

test('list view declares both source columns and marks a source-less request', () => {
    const settings = list_settings();
    assert.deepEqual([...settings.add_fields], ['quotation', 'sales_order', 'customer', 'docstatus']);
    assert.equal(typeof settings.formatters.quotation, 'function');
    assert.equal(typeof settings.formatters.sales_order, 'function');
    const sourceless = {quotation: '', sales_order: ''};
    assert.match(settings.formatters.quotation('', {}, sourceless), /indicator-pill orange/);
    assert.match(settings.formatters.quotation('', {}, sourceless), /无来源/);
    // 另一列不重复挂标签，只留占位
    assert.doesNotMatch(settings.formatters.sales_order('', {}, sourceless), /无来源/);
});

test('list view keeps a partial source readable instead of calling it sourceless', () => {
    const settings = list_settings();
    const from_order = {quotation: '', sales_order: 'SO-0001'};
    assert.doesNotMatch(settings.formatters.quotation('', {}, from_order), /无来源/);
    assert.match(settings.formatters.sales_order('SO-0001', {fieldname: 'sales_order'}, from_order),
        /data-filter="sales_order,=,SO-0001"/);
    const quoted = {quotation: 'QT-0001', sales_order: ''};
    assert.match(settings.formatters.quotation('QT-0001', {fieldname: 'quotation'}, quoted), /data-filter="quotation,=,QT-0001"/);
    assert.doesNotMatch(settings.formatters.sales_order('', {}, quoted), /无来源/);
});

test('list view keeps the clickable source filter and escapes it', () => {
    const settings = list_settings();
    const html = settings.formatters.quotation('<b>QT</b>', {fieldname: 'quotation'},
        {quotation: '<b>QT</b>'});
    assert.match(html, /class="filterable ellipsis"/);
    assert.match(html, /data-filter="quotation,=,&lt;b&gt;QT&lt;\/b&gt;"/);
    assert.doesNotMatch(html, /<b>QT<\/b>/);
});

test('source-less draft shows no source buttons and raises nothing', () => {
    const buttons = form({quotation: '', sales_order: ''}, ['Quotation', 'Sales Order']);
    assert.equal(buttons.has('来源报价'), false);
    assert.equal(buttons.has('来源销售订单'), false);
});

test('roles without commercial DocPerm get no dead source buttons', () => {
    const buttons = form({quotation: 'QT-1', sales_order: 'SO-1'}, []);
    assert.equal(buttons.has('来源报价'), false);
    assert.equal(buttons.has('来源销售订单'), false);
});

test('readable sources keep the existing jump buttons', () => {
    const buttons = form({quotation: 'QT-1', sales_order: 'SO-1'}, ['Quotation', 'Sales Order']);
    assert.equal(buttons.has('来源报价'), true);
    assert.equal(buttons.has('来源销售订单'), true);
});
