// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../api.dart';

class SettingsPage extends StatefulWidget {
  const SettingsPage({super.key, required this.settings});
  final Map<String, dynamic> settings;

  @override
  State<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends State<SettingsPage> {
  late final TextEditingController sshImport;
  late final TextEditingController cloudUrl;
  late final TextEditingController cloudKey;
  bool busy = false;
  bool cloudInsecure = true;

  @override
  void initState() {
    super.initState();
    sshImport = TextEditingController();
    cloudUrl = TextEditingController(text: '${widget.settings['cloud_url'] ?? ''}');
    cloudKey = TextEditingController();
    cloudInsecure = widget.settings['cloud_insecure'] != false;
  }

  @override
  void dispose() {
    sshImport.dispose();
    cloudUrl.dispose();
    cloudKey.dispose();
    super.dispose();
  }

  Future<void> _writeCloud() async {
    final patch = <String, dynamic>{
      'cloud_url': cloudUrl.text.trim(),
      'cloud_insecure': cloudInsecure,
    };
    final key = cloudKey.text.trim();
    if (key.isNotEmpty) {
      final ref = widget.settings['cloud_key']?.toString() ?? '';
      final out = await Core.instance.call('secret_put', {'Ref': ref, 'Secret': key});
      patch['cloud_key'] = (out as Map)['ref'];
    }
    await Core.instance.call('settings', patch);
  }

  Future<void> _saveCloud() async {
    setState(() => busy = true);
    try {
      await _writeCloud();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Cloud settings saved')));
      }
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> _syncCloud() async {
    setState(() => busy = true);
    try {
      await _writeCloud();
      final out = await Core.instance.call('sync_cloud');
      if (mounted) {
        final n = (out is Map) ? out['contacts'] : '';
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Synced $n contacts')));
        Navigator.of(context).pop(true);
      }
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> _export() async {
    setState(() => busy = true);
    try {
      final out = await Core.instance.call('export');
      final text = out is String ? out : out.toString();
      await Clipboard.setData(ClipboardData(text: text));
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Backup JSON copied to clipboard')));
      }
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> _importClipboard() async {
    final data = await Clipboard.getData('text/plain');
    final text = data?.text?.trim() ?? '';
    if (text.isEmpty) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Clipboard is empty')));
      }
      return;
    }
    await _importJson(text);
  }

  Future<void> _importJson(String text) async {
    setState(() => busy = true);
    try {
      await Core.instance.call('import', text);
      if (mounted) Navigator.of(context).pop(true);
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> _importSsh() async {
    final text = sshImport.text.trim();
    if (text.isEmpty) return;
    setState(() => busy = true);
    try {
      await Core.instance.call('import_ssh', text);
      if (mounted) Navigator.of(context).pop(true);
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final origin = Core.instance.origin;
    return Scaffold(
      appBar: AppBar(title: const Text('Settings')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        if (busy) const LinearProgressIndicator(),
        ListTile(
          title: const Text('API origin'),
          subtitle: Text(origin.isEmpty ? '(not started)' : origin),
        ),
        const Divider(),
        Text('Cloud sync', style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: 8),
        TextField(
          controller: cloudUrl,
          decoration: const InputDecoration(
            border: OutlineInputBorder(),
            labelText: 'Cloud URL',
            hintText: 'https://115.230.127.131:9799',
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          controller: cloudKey,
          obscureText: true,
          decoration: const InputDecoration(
            border: OutlineInputBorder(),
            labelText: 'API key',
            hintText: 'Leave blank to keep the stored key',
          ),
        ),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('Allow self-signed certificates'),
          value: cloudInsecure,
          onChanged: busy ? null : (v) => setState(() => cloudInsecure = v),
        ),
        Row(children: [
          OutlinedButton(onPressed: busy ? null : _saveCloud, child: const Text('Save cloud settings')),
          const SizedBox(width: 8),
          FilledButton(onPressed: busy ? null : _syncCloud, child: const Text('Sync now')),
        ]),
        const Divider(),
        ListTile(
          leading: const Icon(Icons.upload_file),
          title: const Text('Export backup'),
          subtitle: const Text('Copy JSON snapshot to clipboard'),
          onTap: busy ? null : _export,
        ),
        ListTile(
          leading: const Icon(Icons.download),
          title: const Text('Import backup'),
          subtitle: const Text('Replace library from clipboard JSON'),
          onTap: busy ? null : _importClipboard,
        ),
        const SizedBox(height: 16),
        Text('Import SSH config', style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: 8),
        TextField(
          controller: sshImport,
          maxLines: 8,
          decoration: const InputDecoration(
            border: OutlineInputBorder(),
            hintText: 'Paste ~/.ssh/config fragment…',
          ),
        ),
        const SizedBox(height: 8),
        FilledButton(onPressed: busy ? null : _importSsh, child: const Text('Import SSH hosts')),
      ]),
    );
  }
}