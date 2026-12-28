# Version is injected by packaging/rpm/Makefile via `zfr version`.
# RPM Version cannot contain '-'; use `zfr version -r` (hyphens → '_').
# srcversion is the unsanitized Meson/git version and names the tarball.
%{!?version:%global version 0.0.0}
%{!?srcversion:%global srcversion %{version}}

%global debug_package %{nil}

Name:           vmcontacts
Version:        %{version}
Release:        1%{?dist}
Summary:        remote machine contact manager

License:        AGPL-3.0-or-later AND MIT
BuildArch:      noarch
URL:            https://github.com/lenik/vmcontacts
Packager:       Lenik <vmcontacts@bodz.net>
Source0:        %{name}-%{srcversion}.tar.xz

BuildRequires:  meson
BuildRequires:  ninja-build
BuildRequires:  python3
BuildRequires:  gettext
BuildRequires:  asciidoctor

Requires:       python3
Requires:       python3-wxpython4
Requires:       openssh-clients

%description
vmcontacts organizes remote machines like contacts in groups and connects to
them over SSH, RDP, VNC and other protocols. It supports jump hosts and
proxies, imports machines from cloud and virtualization providers, and
monitors their state.

%prep
%setup -q -n %{name}-%{srcversion}

%build
meson setup build \
    --prefix=%{_prefix} \
    --bindir=%{_bindir} \
    --datadir=%{_datadir} \
    --mandir=%{_mandir} \
    --sysconfdir=%{_sysconfdir} \
    --localstatedir=%{_localstatedir} \
    --buildtype=plain
meson compile -C build

%install
meson install -C build --destdir=%{buildroot}

%files
%{_bindir}/vmcontacts
%{_datadir}/vmcontacts/
%{_datadir}/applications/vmcontacts.desktop
%{_datadir}/icons/hicolor/scalable/apps/vmcontacts.svg
%{_datadir}/bash-completion/completions/vmcontacts
%{_mandir}/man1/vmcontacts.1*
%{_datadir}/doc/%{name}/
%{_datadir}/locale/*/LC_MESSAGES/vmcontacts.mo

%changelog
* Mon Dec 28 2026 Lenik <vmcontacts@bodz.net>
- Initial package.
