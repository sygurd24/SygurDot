#!/usr/bin/env bash

# Script para instalar y configurar Neovim (sin dependencia de FUSE en Debian netinstall)
set -euo pipefail

if [ "$EUID" -eq 0 ]; then
    echo "Error: ejecuta este script con tu usuario normal (sin sudo)." >&2
    exit 1
fi

if ! command -v sudo >/dev/null 2>&1; then
    echo "Error: sudo no encontrado." >&2
    exit 1
fi

echo "--- Iniciando configuración de Neovim ---"

# 1. Instalar dependencias (incluye unzip para mason.nvim / clangd)
sudo apt update || echo "Aviso: algún repositorio apt falló al actualizar; continuando con caché local..." >&2
sudo apt install -y git ripgrep fd-find build-essential default-jdk maven gradle curl unzip nodejs npm

# 2. Instalar versión reciente de Neovim desde tarball oficial (no requiere fuse3 y funciona multiusuario)
ARCH=$(uname -m)
case "$ARCH" in
    x86_64)  NVIM_ARCH="x86_64" ;;
    aarch64) NVIM_ARCH="arm64" ;;
    *)
        echo "Error: arquitectura no soportada para release oficial de Neovim: $ARCH" >&2
        exit 1
        ;;
esac

TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

NVIM_TAR="nvim-linux-${NVIM_ARCH}.tar.gz"
NVIM_URL="https://github.com/neovim/neovim/releases/latest/download/${NVIM_TAR}"
echo "Descargando Neovim ($NVIM_TAR)..."
curl -fsSL "$NVIM_URL" -o "$TMP_DIR/$NVIM_TAR"
tar -xzf "$TMP_DIR/$NVIM_TAR" -C "$TMP_DIR"

EXTRACTED_DIR="$TMP_DIR/nvim-linux-${NVIM_ARCH}"
if [ ! -x "$EXTRACTED_DIR/bin/nvim" ]; then
    echo "Error: el archivo descargado de Neovim no contiene bin/nvim." >&2
    exit 1
fi

sudo rm -rf /opt/nvim.new
sudo cp -a "$EXTRACTED_DIR" /opt/nvim.new
sudo chown -R root:root /opt/nvim.new
sudo chmod -R a+rX /opt/nvim.new
sudo rm -rf /opt/nvim
sudo mv /opt/nvim.new /opt/nvim
sudo ln -snf /opt/nvim/bin/nvim /usr/local/bin/nvim

# 3. Preparar directorios
mkdir -p "$HOME/.config/nvim/lua"

# 3.5 Crear módulo de persistencia de tema
cat <<'EOF' > "$HOME/.config/nvim/lua/theme_persist.lua"
local M = {}
local theme_file = vim.fn.stdpath("config") .. "/current_theme.txt"
function M.save(theme)
    local file = io.open(theme_file, "w")
    if file then
        file:write(theme)
        file:close()
    end
end
function M.load()
    local file = io.open(theme_file, "r")
    if file then
        local theme = file:read("*all")
        file:close()
        return theme
    end
    return "catppuccin-mocha"
end
return M
EOF

# 4. Generar init.lua
cat <<'EOF' > "$HOME/.config/nvim/init.lua"
vim.g.mapleader = " "
vim.opt.number = true
vim.opt.relativenumber = true
vim.opt.mouse = 'a'
vim.opt.clipboard = 'unnamedplus'
vim.opt.fillchars = { eob = " " }
vim.opt.termguicolors = true

-- Función para aplicar transparencia agresiva
local function apply_transparency()
    local groups = {
        "Normal", "NormalNC", "NonText", "SignColumn", "EndOfBuffer",
        "NvimTreeNormal", "NvimTreeNormalNC", "NvimTreeEndOfBuffer",
        "NvimTreeWinSeparator", "NvimTreeVertSplit", "NvimTreeStatusLine",
        "NvimTreeStatusLineNC", "LineNr", "CursorLineNr", "StatusLine",
        "StatusLineNC", "WinSeparator", "VertSplit", "TelescopeNormal",
        "TelescopeBorder", "TelescopePromptBorder", "MsgArea"
    }
    for _, group in ipairs(groups) do
        vim.api.nvim_set_hl(0, group, { bg = "NONE", ctermbg = "NONE" })
    end
end

-- Persistencia de tema y re-aplicación de transparencia
local theme_persist = require('theme_persist')

vim.api.nvim_create_autocmd("ColorScheme", {
    callback = function()
        -- Guardar el nombre del tema
        local theme = vim.g.colors_name
        if theme then
            theme_persist.save(theme)
        end
        -- Re-aplicar transparencia después de cargar el tema
        apply_transparency()
    end
})

local lazypath = vim.fn.stdpath("data") .. "/lazy/lazy.nvim"
if not (vim.uv or vim.loop).fs_stat(lazypath) then
  vim.fn.system({ "git", "clone", "--filter=blob:none", "https://github.com/folke/lazy.nvim.git", "--branch=stable", lazypath })
end
vim.opt.rtp:prepend(lazypath)

require("lazy").setup({ 
  { "nvim-tree/nvim-tree.lua", version = "*", lazy = false, dependencies = { "nvim-tree/nvim-web-devicons" }, config = function() require("nvim-tree").setup {} vim.keymap.set("n", "<C-n>", ":NvimTreeToggle<CR>") end },
  { "sphamba/smear-cursor.nvim", opts = { cursor_color = "#ffffff" } },
  { "catppuccin/nvim", name = "catppuccin", priority = 1000, config = function()
      require("catppuccin").setup({ 
          transparent_background = true,
          integrations = {
              telescope = { enabled = true },
              bufferline = true,
              mason = true,
              nvimtree = true,
          }
      })
    end
  },
  { "akinsho/bufferline.nvim", version = "*", dependencies = 'nvim-tree/nvim-web-devicons', config = function() 
      require("bufferline").setup{ options = { offsets = {{ filetype = "NvimTree", text = "File Explorer", text_align = "left" }} } } 
    end 
  },
  { "folke/tokyonight.nvim", config = function() 
      require("tokyonight").setup({ 
          transparent = true,
          styles = {
              sidebars = "transparent",
              floats = "transparent",
          }
      }) 
    end 
  },
  { "ellisonleao/gruvbox.nvim" },
  { "Mofiqul/dracula.nvim", config = function() require("dracula").setup({ transparent_bg = true }) end },
  { "nvim-telescope/telescope.nvim", dependencies = { "nvim-lua/plenary.nvim" } },
  { "nvim-telescope/telescope-ui-select.nvim" },
  
  { "williamboman/mason.nvim", config = function() require("mason").setup() end },
  { "williamboman/mason-lspconfig.nvim", config = function() 
      require("mason-lspconfig").setup({ ensure_installed = { "pyright", "lua_ls", "ts_ls", "bashls", "cssls", "jdtls", "clangd" } })
    end 
  },
  { "neovim/nvim-lspconfig", config = function()
      local cap = require('cmp_nvim_lsp').default_capabilities()
      local servers = { "pyright", "lua_ls", "ts_ls", "bashls", "cssls", "jdtls", "clangd" }
      for _, name in ipairs(servers) do
        vim.lsp.config(name, { capabilities = cap })
        vim.lsp.enable(name)
      end
    end
  },
  { "hrsh7th/cmp-nvim-lsp" },
  { "hrsh7th/nvim-cmp", config = function()
      local cmp = require('cmp')
      cmp.setup({
        mapping = cmp.mapping.preset.insert({ ['<C-Space>'] = cmp.mapping.complete(), ['<CR>'] = cmp.mapping.confirm({ select = true }) }),
        sources = cmp.config.sources({ { name = 'nvim_lsp' } })
      })
    end
  }
})

-- Cargar el tema guardado
pcall(vim.cmd.colorscheme, theme_persist.load())

-- Re-aplicar transparencia al final para asegurar
apply_transparency()

vim.keymap.set('n', '<leader>th', ':Telescope colorscheme<CR>', { desc = "Selector de temas" })

-- Atajos para BufferLine
vim.keymap.set('n', '<A-h>', ':BufferLineCyclePrev<CR>', { desc = "Pestaña anterior" })
vim.keymap.set('n', '<A-l>', ':BufferLineCycleNext<CR>', { desc = "Pestaña siguiente" })
vim.keymap.set('n', '<A-w>', ':bdelete<CR>', { desc = "Cerrar pestaña" })

for i = 1, 9 do
  vim.keymap.set('n', '<A-' .. i .. '>', ':BufferLineGoToBuffer ' .. i .. '<CR>')
end
EOF

echo "--- Configuración completada ---"
