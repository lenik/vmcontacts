// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

import 'package:flutter/material.dart';

import '../api.dart';

class FilesPage extends StatefulWidget {
  const FilesPage({super.key, required this.id});
  final String id;
  @override
  State<FilesPage> createState() => _FilesPageState();
}

class _FilesPageState extends State<FilesPage> {
  String? session;
  String path = '/';
  List<Map<String, dynamic>> entries = [];
  String? error;
  bool busy = true;

  @override
  void initState() {
    super.initState();
    _open();
  }

  @override
  void dispose() {
    if (session != null) {
      Core.instance.call('files_close', session);
    }
    super.dispose();
  }

  Future<void> _open() async {
    try {
      final out = Map<String, dynamic>.from(await Core.instance.call('files_open', {'id': widget.id}) as Map);
      session = out['session']?.toString();
      await _list(out['home']?.toString() ?? '/');
    } catch (e) {
      setState(() {
        error = '$e';
        busy = false;
      });
    }
  }

  Future<void> _list(String dir) async {
    setState(() => busy = true);
    try {
      final out = Map<String, dynamic>.from(await Core.instance.call('files_list', {
        'session': session,
        'path': dir,
      }) as Map);
      setState(() {
        path = out['path']?.toString() ?? dir;
        entries = [
          for (final e in out['entries'] as List? ?? [])
            if (e is Map) Map<String, dynamic>.from(e),
        ];
        busy = false;
        error = null;
      });
    } catch (e) {
      setState(() {
        error = '$e';
        busy = false;
      });
    }
  }

  String get parent {
    if (path == '/' || path.isEmpty) return '/';
    final i = path.lastIndexOf('/');
    return i <= 0 ? '/' : path.substring(0, i);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(path)),
      body: Column(children: [
        if (busy) const LinearProgressIndicator(),
        if (error != null) Padding(padding: const EdgeInsets.all(12), child: Text(error!)),
        Expanded(
          child: ListView(children: [
            if (path != '/')
              ListTile(leading: const Icon(Icons.arrow_upward), title: const Text('..'), onTap: () => _list(parent)),
            for (final e in entries)
              ListTile(
                leading: Icon(e['dir'] == true ? Icons.folder : Icons.insert_drive_file),
                title: Text('${e['name']}'),
                subtitle: Text(e['dir'] == true ? '' : '${e['size'] ?? ''}'),
                onTap: e['dir'] == true ? () => _list(path.endsWith('/') ? '$path${e['name']}' : '$path/${e['name']}') : null,
              ),
          ]),
        ),
      ]),
    );
  }
}
