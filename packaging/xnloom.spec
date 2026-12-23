# Built by packaging/build-rpm.sh from files it has already compiled; nothing is fetched here.
%bcond desktop 1
%global debug_package %{nil}
%global __brp_mangle_shebangs %{nil}
%global __brp_python_bytecompile %{nil}
%global _build_id_links none
# The bundled Python packages are this package's own: they neither satisfy nor need anything on the system.
%global __provides_exclude_from ^%{_libdir}/xnloom/.*$
%global __requires_exclude_from ^%{_libdir}/xnloom/.*$

Name:           xnloom
Version:        %{xn_version}
Release:        %{xn_release}%{?dist}
Summary:        Local-first AI harness: command line and local server
License:        %{xn_license}
Requires:       python(abi) = %{xn_python}
Requires:       bubblewrap
Recommends:     ripgrep
Recommends:     git-core

%description
xnloom, by Xnett. Chat, build and automate with your own models, skills and tools.

%if %{with desktop}
%package desktop
Summary:        xnloom desktop, the window of the local-first AI harness
Requires:       %{name}%{?_isa} = %{version}-%{release}
Requires:       webkit2gtk4.1

%description desktop
xnloom desktop: the window of xnloom, by Xnett.
%endif

%install
cp -a %{xn_stage}/. %{buildroot}/

%files
%{_bindir}/xnloom
%{_bindir}/xnloom-tui
%{_libdir}/xnloom
%license %{_datadir}/licenses/xnloom

%if %{with desktop}
%files desktop
%{_bindir}/xnloom-desktop
%{_datadir}/applications/xnloom.desktop
%{_datadir}/icons/hicolor/*/apps/xnloom.*
%endif
