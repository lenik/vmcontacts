// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

import 'package:flutter/material.dart';

import '../api.dart';
import '../models.dart';

class EditorPage extends StatefulWidget {
  const EditorPage({super.key, this.contact});
  final Contact? contact;
  @override
  State<EditorPage> createState() => _EditorPageState();
}

class _EditorPageState extends State<EditorPage> {
  late final TextEditingController name;
  late final TextEditingController host;
  late final TextEditingController user;
  late final TextEditingController port;
  String os = 'linux';
  String protocol = 'ssh';
  bool busy = false;

  @override
  void initState() {
    super.initState();
    final c = widget.contact;
    final e = (c?.endpoints.isNotEmpty ?? false) ? c!.endpoints.first : null;
    name = TextEditingController(text: c?.name ?? '');
    host = TextEditingController(text: e?.host ?? '');
    user = TextEditingController(text: e?.user ?? '');
    port = TextEditingController(text: e == null || e.port == 0 ? '' : '${e.port}');
    os = c?.os.isNotEmpty == true ? c!.os : 'linux';
    protocol = e?.protocol ?? 'ssh';
  }

  @override
  void dispose() {
    name.dispose();
    host.dispose();
    user.dispose();
    port.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    setState(() => busy = true);
    try {
      final p = int.tryParse(port.text.trim()) ?? 0;
      await Core.instance.call('save_contact', {
        'id': widget.contact?.id ?? '',
        'name': name.text.trim(),
        'os': os,
        'description': widget.contact?.description ?? '',
        'group': widget.contact?.group ?? '',
        'tags': widget.contact?.tags ?? [],
        'endpoints': [
          {
            'protocol': protocol,
            'host': host.text.trim(),
            'port': p,
            'user': user.text.trim(),
            'label': '',
            'route': widget.contact?.endpoints.isNotEmpty == true ? widget.contact!.endpoints.first.route : '',
          }
        ],
      });
      if (mounted) Navigator.of(context).pop(true);
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(widget.contact == null ? 'New contact' : 'Edit contact')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        TextField(controller: name, decoration: const InputDecoration(labelText: 'Name')),
        const SizedBox(height: 12),
        DropdownButtonFormField<String>(
          initialValue: os,
          decoration: const InputDecoration(labelText: 'OS'),
          items: const [
            DropdownMenuItem(value: 'linux', child: Text('Linux')),
            DropdownMenuItem(value: 'windows', child: Text('Windows')),
            DropdownMenuItem(value: 'macos', child: Text('macOS')),
            DropdownMenuItem(value: 'bsd', child: Text('BSD')),
            DropdownMenuItem(value: 'container', child: Text('Container')),
          ],
          onChanged: (v) => setState(() => os = v ?? 'linux'),
        ),
        const SizedBox(height: 12),
        DropdownButtonFormField<String>(
          initialValue: protocol,
          decoration: const InputDecoration(labelText: 'Protocol'),
          items: const [
            DropdownMenuItem(value: 'ssh', child: Text('SSH')),
            DropdownMenuItem(value: 'rdp', child: Text('RDP')),
            DropdownMenuItem(value: 'vnc', child: Text('VNC')),
            DropdownMenuItem(value: 'web', child: Text('Web')),
            DropdownMenuItem(value: 'docker', child: Text('Docker')),
          ],
          onChanged: (v) => setState(() => protocol = v ?? 'ssh'),
        ),
        const SizedBox(height: 12),
        TextField(controller: host, decoration: const InputDecoration(labelText: 'Host')),
        const SizedBox(height: 12),
        TextField(controller: user, decoration: const InputDecoration(labelText: 'User')),
        const SizedBox(height: 12),
        TextField(controller: port, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'Port')),
        const SizedBox(height: 24),
        FilledButton(onPressed: busy ? null : _save, child: const Text('Save')),
      ]),
    );
  }
}
