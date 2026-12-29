// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../api.dart';
import '../models.dart';
import 'editor.dart';
import 'files.dart';
import 'terminal.dart';

class ContactPage extends StatefulWidget {
  const ContactPage({super.key, required this.id});
  final String id;
  @override
  State<ContactPage> createState() => _ContactPageState();
}

class _ContactPageState extends State<ContactPage> {
  Contact? contact;
  String? error;
  bool busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final snap = Snapshot.fromJson(await Core.instance.snapshot());
      Contact? found;
      for (final x in snap.contacts) {
        if (x.id == widget.id) found = x;
      }
      setState(() => contact = found);
    } catch (e) {
      setState(() => error = '$e');
    }
  }

  Future<void> _connect({int index = 0, bool sudo = false, bool term = false}) async {
    setState(() => busy = true);
    try {
      final out = Map<String, dynamic>.from(await Core.instance.call('connect', {
        'id': widget.id,
        'index': index,
        'sudo': sudo,
        'term': term,
      }) as Map);
      if (!mounted) return;
      if (out['page'] != null) {
        await Navigator.of(context).push(MaterialPageRoute(
          builder: (_) => TerminalPage(url: out['page'].toString(), session: out['session']?.toString() ?? ''),
        ));
      } else if (out['url'] != null) {
        final uri = Uri.parse(out['url'].toString());
        if (!await launchUrl(uri, mode: LaunchMode.externalApplication)) {
          throw ApiException('Cannot open $uri');
        }
      }
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> _power(String action) async {
    try {
      await Core.instance.call('power', {'id': widget.id, 'action': action});
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$action sent')));
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final c = contact;
    if (error != null) return Scaffold(appBar: AppBar(), body: Center(child: Text(error!)));
    if (c == null) return const Scaffold(body: Center(child: CircularProgressIndicator()));
    return Scaffold(
      appBar: AppBar(
        title: Text(c.name),
        actions: [
          IconButton(
            icon: const Icon(Icons.edit),
            onPressed: () async {
              final ok = await Navigator.of(context).push<bool>(MaterialPageRoute(builder: (_) => EditorPage(contact: c)));
              if (ok == true) _load();
            },
          ),
          PopupMenuButton<String>(
            onSelected: _power,
            itemBuilder: (_) => const [
              PopupMenuItem(value: 'start', child: Text('Start')),
              PopupMenuItem(value: 'stop', child: Text('Stop')),
              PopupMenuItem(value: 'reboot', child: Text('Reboot')),
            ],
          ),
        ],
      ),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        if (c.description.isNotEmpty) Text(c.description),
        const SizedBox(height: 8),
        Wrap(spacing: 8, runSpacing: 8, children: [
          Chip(label: Text(c.state)),
          if (c.os.isNotEmpty) Chip(label: Text(c.os)),
          if (c.publicIPs.isNotEmpty) Chip(label: Text(c.publicIPs)),
          if (c.region.isNotEmpty) Chip(label: Text(c.region)),
          ...c.tags.map((t) => Chip(label: Text(t))),
        ]),
        const SizedBox(height: 16),
        if (busy) const LinearProgressIndicator(),
        ...List.generate(c.endpoints.length, (i) {
          final e = c.endpoints[i];
          return Card(
            child: ListTile(
              leading: Icon(_icon(e.protocol)),
              title: Text(e.title),
              subtitle: Text([
                if (e.user.isNotEmpty) '${e.user}@',
                e.host,
                if (e.port > 0) ':${e.port}',
              ].join()),
              onTap: () => _connect(index: i, term: e.protocol == 'ssh' || e.protocol == 'docker'),
              onLongPress: e.protocol == 'ssh'
                  ? () => _connect(index: i, sudo: true, term: true)
                  : null,
            ),
          );
        }),
        const SizedBox(height: 8),
        FilledButton.tonalIcon(
          onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => FilesPage(id: c.id))),
          icon: const Icon(Icons.folder_open),
          label: const Text('Files'),
        ),
      ]),
    );
  }

  IconData _icon(String p) => switch (p) {
        'ssh' || 'docker' => Icons.terminal,
        'rdp' => Icons.desktop_windows,
        'vnc' || 'tigervnc' || 'spice' => Icons.desktop_mac,
        'web' => Icons.language,
        _ => Icons.cable,
      };
}
