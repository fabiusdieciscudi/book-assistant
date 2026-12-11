#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
The infrastructure shared by the commands that use the Claude API (grammarcheck, llmtask): reading the paragraphs,
the API client, the local cache, the common options, parallel requests and --verbose. It registers no command.
"""
