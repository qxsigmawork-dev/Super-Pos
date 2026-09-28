const path = require('path');
const fs = require('fs/promises');
const express = require('express');
const cors = require('cors');
const pino = require('pino');

const app = express();
const PORT = Number(process.env.PORT) || 3000;
const AUTH_DIRECTORY = process.env.WHATSAPP_AUTH_DIR || path.join(__dirname, 'auth_info_baileys');
const logger = pino({ level: 'silent' });

app.use(cors());
app.use(express.json());

let baileys;
let sock = null;
let currentQR = '';
let connectionStatus = 'disconnected';
let isConnecting = false;
let isLoggingOut = false;
let reconnectTimer = null;

function scheduleReconnect() {
  if (reconnectTimer || connectionStatus === 'logged_out') {
    return;
  }

  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    startWhatsApp();
  }, 2000);
}

async function startWhatsApp() {
  if (isConnecting || connectionStatus === 'logged_out') {
    return;
  }

  isConnecting = true;
  connectionStatus = 'connecting';

  try {
    if (!baileys) {
      // Baileys v7 is ESM-only; this file remains compatible with the CommonJS project.
      baileys = await import('@whiskeysockets/baileys');
    }

    const { state, saveCreds } = await baileys.useMultiFileAuthState(AUTH_DIRECTORY);
    const socket = baileys.default({
      auth: state,
      logger,
    });
    sock = socket;

    socket.ev.on('creds.update', saveCreds);
    socket.ev.on('connection.update', ({ connection, lastDisconnect, qr }) => {
      if (qr) {
        currentQR = qr;
        connectionStatus = 'waiting_for_scan';
      }

      if (connection === 'open') {
        currentQR = '';
        connectionStatus = 'connected';
        console.log('WhatsApp connected.');
      } else if (connection === 'close') {
        const statusCode = lastDisconnect?.error?.output?.statusCode;
        const loggedOut = statusCode === baileys.DisconnectReason.loggedOut;

        if (sock === socket) {
          sock = null;
        }
        currentQR = '';
        connectionStatus = isLoggingOut ? 'disconnected' : (loggedOut ? 'logged_out' : 'disconnected');

        if (isLoggingOut) {
          return;
        }
        if (loggedOut) {
          console.error('WhatsApp session logged out. Remove the auth folder and scan a new QR code to reconnect.');
        } else {
          console.warn('WhatsApp connection closed. Reconnecting shortly...');
          scheduleReconnect();
        }
      }
    });
  } catch (error) {
    sock = null;
    currentQR = '';
    connectionStatus = 'disconnected';
    console.error('Failed to start WhatsApp connection:', error.message);
    scheduleReconnect();
  } finally {
    isConnecting = false;
  }
}

app.get('/status', (req, res) => {
  return res.json({ status: connectionStatus, qr: currentQR });
});

app.post('/logout', async (req, res) => {
  const activeSocket = sock;
  isLoggingOut = true;
  currentQR = '';
  connectionStatus = 'disconnected';

  let logoutError = null;
  try {
    if (activeSocket) {
      await activeSocket.logout();
    }
  } catch (error) {
    logoutError = error;
  }

  try {
    await fs.rm(AUTH_DIRECTORY, { recursive: true, force: true });
    if (sock === activeSocket) {
      sock = null;
    }
    if (logoutError) {
      return res.status(500).json({
        status: 'error',
        message: `Session files cleared, but WhatsApp logout failed: ${logoutError.message}`,
      });
    }
    return res.json({ status: 'success', message: 'WhatsApp disconnected and session cleared.' });
  } catch (error) {
    return res.status(500).json({
      status: 'error',
      message: `Could not clear the WhatsApp session: ${error.message}`,
    });
  } finally {
    isLoggingOut = false;
  }
});

app.post('/send-message', async (req, res) => {
  const { number, message } = req.body || {};

  if (typeof number !== 'string' || typeof message !== 'string' || !message.trim()) {
    return res.status(400).json({
      status: 'error',
      message: 'Both number and a non-empty message are required.',
    });
  }

  const numberWithoutJid = number.trim().replace(/@s\.whatsapp\.net$/i, '');
  const normalizedNumber = numberWithoutJid.replace(/\D/g, '');
  if (!normalizedNumber) {
    return res.status(400).json({
      status: 'error',
      message: 'The number must contain digits, including its country code.',
    });
  }

  if (!sock || connectionStatus !== 'connected') {
    return res.status(503).json({
      status: 'error',
      message: 'WhatsApp is not connected yet.',
    });
  }

  const jid = `${normalizedNumber}@s.whatsapp.net`;
  try {
    await sock.sendMessage(jid, { text: message.trim() });
    return res.json({
      status: 'success',
      message: 'WhatsApp message sent successfully.',
    });
  } catch (error) {
    console.error('Failed to send WhatsApp message:', error.message);
    return res.status(500).json({
      status: 'error',
      message: error.message || 'Failed to send WhatsApp message.',
    });
  }
});

app.post('/send-pdf', async (req, res) => {
  const { number, pdf_path, caption = '', filename } = req.body || {};

  if (typeof number !== 'string' || typeof pdf_path !== 'string') {
    return res.status(400).json({
      status: 'error',
      message: 'Both number and pdf_path are required.',
    });
  }

  const numberWithoutJid = number.trim().replace(/@s\.whatsapp\.net$/i, '');
  const normalizedNumber = numberWithoutJid.replace(/\D/g, '');
  if (!normalizedNumber) {
    return res.status(400).json({
      status: 'error',
      message: 'The number must contain digits, including its country code.',
    });
  }
  if (!path.isAbsolute(pdf_path)) {
    return res.status(400).json({ status: 'error', message: 'pdf_path must be an absolute file path.' });
  }

  if (!sock || connectionStatus !== 'connected') {
    return res.status(503).json({ status: 'error', message: 'WhatsApp is not connected yet.' });
  }

  try {
    await fs.access(pdf_path);
    const jid = `${normalizedNumber}@s.whatsapp.net`;
    await sock.sendMessage(jid, {
      document: { url: pdf_path },
      mimetype: 'application/pdf',
      fileName: typeof filename === 'string' && filename.trim() ? filename.trim() : path.basename(pdf_path),
      caption: typeof caption === 'string' ? caption : '',
    });
    return res.json({ status: 'success', message: 'PDF sent successfully.' });
  } catch (error) {
    console.error('Failed to send WhatsApp PDF:', error.message);
    return res.status(500).json({
      status: 'error',
      message: error.message || 'Failed to send WhatsApp PDF.',
    });
  }
});

app.listen(PORT, '127.0.0.1', () => {
  console.log(`WhatsApp bridge API listening at http://127.0.0.1:${PORT}`);
  startWhatsApp();
});
