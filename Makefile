# Makefile — Baxters Smart File Cabinet
# SAFETY: All paths are relative. Never use $(shell pwd) or absolute paths.
# This prevents catastrophic rm -rf bugs from path-with-spaces issues.

MAKEFILE_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
APP_NAME := bsfc
VERSION := 1.0.0
DEB_NAME := $(APP_NAME)_$(VERSION)_all.deb

.PHONY: all test lint run clean deb install uninstall test-cov

all: lint test

test:
	cd "$(MAKEFILE_DIR)" && PYTHONPATH=src python3 -m pytest tests/ -v -m "not ui"

test-all:
	cd "$(MAKEFILE_DIR)" && PYTHONPATH=src python3 -m pytest tests/ -v

test-cov:
	cd "$(MAKEFILE_DIR)" && PYTHONPATH=src python3 -m pytest tests/ --cov=src/bsfc --cov-report=term -m "not ui"

lint:
	cd "$(MAKEFILE_DIR)" && python3 -m py_compile \
		src/bsfc/__init__.py \
		src/bsfc/__main__.py \
		src/bsfc/config.py \
		src/bsfc/errors.py \
		src/bsfc/logger.py \
		src/bsfc/state.py \
		src/bsfc/intake.py \
		src/bsfc/comfyui_client.py \
		src/bsfc/comfyui_hooks.py \
		src/bsfc/metadata_normalizer.py \
		src/bsfc/duplicate_resolver.py \
		src/bsfc/junk_filter.py \
		src/bsfc/library_organizer.py \
		src/bsfc/timeline_engine.py \
		src/bsfc/search_engine.py \
		src/bsfc/orchestrator.py \
		src/bsfc/main.py \
		src/bsfc/loaders/__init__.py \
		src/bsfc/loaders/base_loader.py \
		src/bsfc/loaders/audio_loader.py \
		src/bsfc/loaders/image_loader.py \
		src/bsfc/loaders/video_loader.py \
		src/bsfc/loaders/document_loader.py \
		src/bsfc/gui/__init__.py \
		src/bsfc/gui/panel.py \
		src/bsfc/gui/sections.py \
		src/bsfc/gui/settings.py
	@echo "Lint: OK"

run:
	cd "$(MAKEFILE_DIR)" && PYTHONPATH=src python3 -m bsfc

clean:
	find "$(MAKEFILE_DIR)" -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find "$(MAKEFILE_DIR)" -name "*.pyc" -delete 2>/dev/null || true
	rm -rf "$(MAKEFILE_DIR)/deb_build" 2>/dev/null || true
	@echo "Clean: OK"

deb: lint test
	python3 "$(MAKEFILE_DIR)/packaging/generate_icon.py"
	mkdir -p "$(MAKEFILE_DIR)/deb_build/DEBIAN"
	mkdir -p "$(MAKEFILE_DIR)/deb_build/usr/lib/$(APP_NAME)/src"
	mkdir -p "$(MAKEFILE_DIR)/deb_build/usr/bin"
	mkdir -p "$(MAKEFILE_DIR)/deb_build/usr/share/applications"
	mkdir -p "$(MAKEFILE_DIR)/deb_build/usr/share/icons/hicolor/48x48/apps"
	mkdir -p "$(MAKEFILE_DIR)/deb_build/usr/share/icons/hicolor/128x128/apps"
	mkdir -p "$(MAKEFILE_DIR)/deb_build/etc/$(APP_NAME)"
	cp -r "$(MAKEFILE_DIR)/src/bsfc" "$(MAKEFILE_DIR)/deb_build/usr/lib/$(APP_NAME)/src/"
	cp "$(MAKEFILE_DIR)/packaging/bsfc" "$(MAKEFILE_DIR)/deb_build/usr/bin/$(APP_NAME)"
	chmod 755 "$(MAKEFILE_DIR)/deb_build/usr/bin/$(APP_NAME)"
	cp "$(MAKEFILE_DIR)/packaging/bsfc.desktop" "$(MAKEFILE_DIR)/deb_build/usr/share/applications/"
	cp "$(MAKEFILE_DIR)/packaging/DEBIAN/control" "$(MAKEFILE_DIR)/deb_build/DEBIAN/control"
	cp "$(MAKEFILE_DIR)/packaging/DEBIAN/postinst" "$(MAKEFILE_DIR)/deb_build/DEBIAN/postinst"
	chmod 755 "$(MAKEFILE_DIR)/deb_build/DEBIAN/postinst"
	cp "$(MAKEFILE_DIR)/packaging/icons/bsfc_48x48.png" \
		"$(MAKEFILE_DIR)/deb_build/usr/share/icons/hicolor/48x48/apps/bsfc.png" 2>/dev/null || true
	cp "$(MAKEFILE_DIR)/packaging/icons/bsfc_128x128.png" \
		"$(MAKEFILE_DIR)/deb_build/usr/share/icons/hicolor/128x128/apps/bsfc.png" 2>/dev/null || true
	dpkg-deb --build "$(MAKEFILE_DIR)/deb_build" "$(MAKEFILE_DIR)/$(DEB_NAME)"
	@echo "Built: $(DEB_NAME)"

install:
	sudo dpkg -i "$(MAKEFILE_DIR)/$(DEB_NAME)"

uninstall:
	sudo dpkg -r $(APP_NAME)
