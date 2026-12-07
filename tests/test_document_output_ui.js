const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const SCRIPT = 'reli_lims/public/js/document_output.js';

function load({templates = [{name: 'commission', title: '检测委托单',
    formats: ['pdf', 'docx'], default_format: 'pdf'}], fail = false, failList = false,
    latest = {generation: 'DSG-1', title: '检测报价单', file_url: '/private/files/qtn.pdf'},
    latestFails = false} = {}) {
    const handlers = {}, calls = [], messages = [];
    let dialog;
    const buttons = {};
    const frappe = {ui: {form: {on(dt, events) {handlers[dt] = events;}}, Dialog: class {
        constructor(config) {this.config = config; dialog = this;}
        show() {} hide() {this.hidden = true;}
        disable_primary_action() {this.disabled = true;}
        enable_primary_action() {this.disabled = false;}
        get_value() {return this.config.fields[0].default;}
        set_value(fieldname, value) {this.values = {...this.values, [fieldname]: value};}
        set_df_property(fieldname, prop, value) {this.props = {...this.props, [fieldname]: value};}
    }}, call: async options => {
        calls.push(options);
        if (options.method.endsWith('list_source_templates')) {
            if (failList) throw Error('method not deployed');
            return {message: templates};
        }
        if (options.method.endsWith('latest_output.latest')) {
            if (latestFails) throw Error('Insufficient Permission for Generated Document');
            return {message: latest};
        }
        if (fail) throw Error('wekona_documents unavailable');
        return {message: {generation: 'GEN-1', file_name: '委托单.pdf',
            file_url: '/private/files/commission.pdf'}};
    }, msgprint(message) {messages.push(message);}, utils: {escape_html: v => v}};
    const context = {frappe, __: v => v};
    vm.runInNewContext(fs.readFileSync(SCRIPT, 'utf8'), context);
    vm.runInNewContext(fs.readFileSync(SCRIPT, 'utf8'), context); // hooks loaded again for another form
    return {handlers, calls, messages, form: () => {
        const frm = {doc: {name: 'SOURCE-1', modified: '2026-12-06 10:00:00'},
            perm: [{read: 1, print: 1}], is_new: () => false, is_dirty: () => frm.dirty,
            dirty: false, add_custom_button(label, cb) {buttons[label] = cb;},
            reload_doc() {}};
        return frm;
    }, click: (label = '生成文档') => buttons[label](), dialog: () => dialog,
    fail: v => (fail = v), buttons: () => buttons};
}

test('three native forms share one dialog that delegates rendering to wekona_documents', async () => {
    const ui = load();
    assert.equal(Object.keys(ui.handlers).length, 3);
    for (const dt of ['Quotation', 'Test Request', 'Test Report']) {
        const frm = ui.form();
        ui.handlers[dt].refresh(frm);

        frm.dirty = true;
        const before = ui.calls.length;
        await ui.click();
        assert.equal(ui.calls.length, before, 'dirty source must not open the dialog');

        frm.dirty = false;
        await ui.click();
        assert.deepEqual(JSON.parse(JSON.stringify(ui.calls.at(-1).args)), {source_doctype: dt});
        assert.ok(ui.calls.at(-1).method.endsWith('list_source_templates'));

        assert.equal(ui.dialog().config.fields[1].default, 'pdf');
        assert.deepEqual(JSON.parse(JSON.stringify(ui.dialog().config.fields[1].options)),
            [{value: 'pdf', label: 'PDF'}, {value: 'docx', label: 'Word'}]);

        frm.dirty = true;
        let calls = ui.calls.length;
        await ui.dialog().config.primary_action({template: 'commission', output_format: 'pdf'});
        assert.equal(ui.calls.length, calls, 'dirty source must not reach generation');

        frm.dirty = false;
        await ui.dialog().config.primary_action({template: 'commission', output_format: 'pdf'});
        const call = ui.calls.at(-1);
        assert.ok(call.method.endsWith('generate_blocks'));
        assert.equal(call.type, 'POST');
        assert.deepEqual(JSON.parse(JSON.stringify(call.args)), {template: 'commission', source_doctype: dt,
            source_name: 'SOURCE-1', expected_modified: '2026-12-06 10:00:00', output_format: 'pdf'});
        assert.ok(ui.dialog().hidden);
        assert.match(ui.messages.at(-1).message, /commission\.pdf/);
    }
});

test('a source without a mapped template explains itself instead of calling a renderer', async () => {
    const ui = load({templates: []});
    const frm = ui.form();
    ui.handlers['Test Report'].refresh(frm);
    await ui.click();
    assert.equal(ui.calls.length, 1);
    assert.ok(ui.calls[0].method.endsWith('list_source_templates'));
    assert.equal(ui.dialog(), undefined);
    assert.match(ui.messages.at(-1), /文档中心/);
});

test('a failed wekona_documents call re-enables generation for a retry', async () => {
    const ui = load();
    const frm = ui.form();
    ui.handlers['Quotation'].refresh(frm);
    await ui.click();
    ui.fail(true);
    await assert.rejects(ui.dialog().config.primary_action({template: 'commission', output_format: 'pdf'}));
    assert.equal(ui.dialog().disabled, false);
    ui.fail(false);
    await ui.dialog().config.primary_action({template: 'commission', output_format: 'docx'});
    assert.equal(ui.calls.at(-1).args.output_format, 'docx');
});

test('a missing list_source_templates reports itself instead of failing silently', async () => {
    const ui = load({failList: true});
    const frm = ui.form();
    ui.handlers['Test Request'].refresh(frm);
    await ui.click();
    assert.equal(ui.calls.length, 1);
    assert.equal(ui.dialog(), undefined);
    assert.match(ui.messages.at(-1), /读取文档模板失败/);
});

test('recent output comes from the reli_lims entry point, not wekona_documents', async () => {
    const ui = load();
    const frm = ui.form();
    ui.handlers['Quotation'].refresh(frm);

    await ui.click('最近生成文档');

    const call = ui.calls.at(-1);
    assert.ok(call.method.endsWith('reli_lims.latest_output.latest'));
    assert.deepEqual(JSON.parse(JSON.stringify(call.args)),
        {source_doctype: 'Quotation', source_name: 'SOURCE-1'});
    assert.equal(ui.messages.at(-1).indicator, 'gray');
    assert.match(ui.messages.at(-1).message, /qtn\.pdf/);
});

test('a denied or broken recent-output call degrades to a gray note instead of a red error', async () => {
    const ui = load({latestFails: true});
    const frm = ui.form();
    ui.handlers['Test Request'].refresh(frm);

    await ui.click('最近生成文档');

    const last = ui.messages.at(-1);
    assert.equal(last.indicator, 'gray');
    assert.doesNotMatch(String(last.message), /Insufficient Permission/);
    assert.match(String(last.message), /还没有可查看的生成文档/);
});

test('an empty recent output shows a gray empty state', async () => {
    const ui = load({latest: {}});
    const frm = ui.form();
    ui.handlers['Test Report'].refresh(frm);

    await ui.click('最近生成文档');

    assert.equal(ui.messages.at(-1).indicator, 'gray');
    assert.match(String(ui.messages.at(-1).message), /还没有可查看的生成文档/);
});
