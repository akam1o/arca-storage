Name:           arca-storage
Version:        0.1.0
Release:        1%{?dist}
Summary:        Arca Storage (CLI/API) with embedded venv
License:        Apache-2.0
URL:            https://github.com/akam1o/arca-storage
Source0:        %{name}.tar.gz
Source1:        %{name}-wheelhouse.tar.gz

# systemd-rpm-macros isn't always installed in minimal build containers.
%{!?_unitdir:%global _unitdir %{_prefix}/lib/systemd/system}

# This package embeds a Python virtualenv with prebuilt wheels (including
# compiled extension modules). Generating debuginfo/debugsource subpackages from
# these vendored artifacts is not useful and may fail (e.g. empty debugsource
# file lists). Disable automatic debug subpackages.
%global debug_package %{nil}
# The copied venv interpreter shares a build ID with the system Python RPM.
# Keep its private binaries from creating conflicting global build-ID links.
%global _build_id_links none

%if 0%{?rhel} == 9
%global arca_python python3.11
%else
%global arca_python python3
%endif

BuildRequires:  %{arca_python} >= 3.10
BuildRequires:  %{arca_python}-pip

Requires:       %{arca_python} >= 3.10

%description
Software-defined storage control-plane with Pacemaker/DRBD/NFS-Ganesha integration.

%prep
%autosetup -n arca-storage

%build
:

%install
rm -rf %{buildroot}

# Embedded venv
install -d %{buildroot}/opt/arca-storage
%{arca_python} -m venv --copies %{buildroot}/opt/arca-storage/venv
tar -C %{_builddir}/%{name} -xzf %{SOURCE1}
%{buildroot}/opt/arca-storage/venv/bin/pip install --no-index --find-links %{_builddir}/%{name}/packaging/wheelhouse "arca-storage==%{version}"

# RPM forbids references to the buildroot path in packaged files.
# venv-generated scripts embed the absolute venv path, so rewrite it to the
# final install prefix (/opt/arca-storage/venv).
LC_ALL=C grep -rlI "%{buildroot}" %{buildroot}/opt/arca-storage/venv | while read -r f; do
  sed -i "s|%{buildroot}||g" "$f"
done

# Wrappers
install -d %{buildroot}%{_bindir}
install -m 0755 packaging/wrappers/arca %{buildroot}%{_bindir}/arca
install -m 0755 packaging/wrappers/arca-storage-api %{buildroot}%{_bindir}/arca-storage-api

# Configs
install -d %{buildroot}%{_sysconfdir}/arca-storage
install -m 0644 arca_storage/arca_storage/resources/config/config.toml %{buildroot}%{_sysconfdir}/arca-storage/config.toml
install -m 0600 arca_storage/arca_storage/resources/config/api.env %{buildroot}%{_sysconfdir}/arca-storage/api.env
install -m 0644 arca_storage/arca_storage/resources/systemd/arca-storage.env %{buildroot}%{_sysconfdir}/arca-storage/arca-storage.env

# systemd units
install -d %{buildroot}%{_unitdir}
install -m 0644 arca_storage/arca_storage/resources/systemd/arca-storage-api.service %{buildroot}%{_unitdir}/arca-storage-api.service
install -m 0644 arca_storage/arca_storage/resources/systemd/nfs-ganesha@.service %{buildroot}%{_unitdir}/nfs-ganesha@.service
install -m 0644 arca_storage/arca_storage/resources/systemd/nfs-ganesha-host@.service %{buildroot}%{_unitdir}/nfs-ganesha-host@.service

# Pacemaker RA
install -d %{buildroot}%{_prefix}/lib/ocf/resource.d/local
install -m 0755 arca_storage/arca_storage/resources/pacemaker/NetnsVlan %{buildroot}%{_prefix}/lib/ocf/resource.d/local/NetnsVlan

# Single-active boot recovery
install -d %{buildroot}%{_prefix}/libexec/arca-storage
install -m 0755 contrib/boot_recovery/arca_boot.py %{buildroot}%{_prefix}/libexec/arca-storage/arca_boot.py
install -m 0644 arca_storage/arca_storage/resources/systemd/arca-boot-recovery.service %{buildroot}%{_unitdir}/arca-boot-recovery.service

%files
%license LICENSE
%{_bindir}/arca
%{_bindir}/arca-storage-api
/opt/arca-storage/venv
%config(noreplace) %{_sysconfdir}/arca-storage/config.toml
%config(noreplace) %{_sysconfdir}/arca-storage/api.env
%config(noreplace) %{_sysconfdir}/arca-storage/arca-storage.env
%{_unitdir}/arca-storage-api.service
%{_unitdir}/nfs-ganesha@.service
%{_unitdir}/nfs-ganesha-host@.service
%{_unitdir}/arca-boot-recovery.service
%{_prefix}/lib/ocf/resource.d/local/NetnsVlan
%{_prefix}/libexec/arca-storage/arca_boot.py

%changelog
* Wed Dec 31 2025 Arca Project <arca-project@ark-networks.net> - 0.1.0-1
- Initial package.
