const path = require('path');
const fs = require('fs/promises');
const express = require('express');
const cors = require('cors');
const pino = require('pino');

const app = express();
const PORT = Number(process.env.PORT) || 3000;
const AUTH_DIRECTORY = process.env.WHATSAPP_AUTH_DIR || path.join(__dirname, 'auth_info_baileys');
const logger = pino({ level: process.env.WHATSAPP_BAILEYS_LOG_LEVEL || 'warn' });

app.use(cors());
app.use(express.json());

let baileys;
let protocolVersion = null;
let sock = null;
let currentQR = '';
let connectionStatus = 'disconnected';
let isConnecting = false;
let isLoggingOut = false;
let reconnectTimer = null;
let connectionAttemptTimer = null;
let lastError = '';
let updatedAt = new Date().toISOString();
let reconnectAttempt = 0;
let activeStartAttempt = 0;
const CONNECTION_TIMEOUT_MS = 45000;
const VERSION_FETCH_TIMEOUT_MS = 8000;

function setConnectionStatus(status, error = lastError) {
  connectionStatus = status;
  lastError = error;
  updatedAt = new Date().toISOString();
}

function clearConnectionAttemptTimer() {
  if (connectionAttemptTimer) {
    clearTimeout(connectionAttemptTimer);
    connectionAttemptTimer = null;
  }
}

function logBridgeEvent(message, level = 'info') {
  console[level](`[${new Date().toISOString()}] ${message}`);
}

function formatConnectionError(error) {
  const details = [];
  const statusCode = error?.output?.statusCode;
  const reason = error?.data?.reason;
  if (statusCode !== undefined) {
    details.push(`status ${statusCode}`);
  }
  if (reason !== undefined && String(reason) !== String(statusCode)) {
    details.push(`reason ${reason}`);
  }
  const message = error?.message || 'Unknown connection error';
  return details.length ? `${message} (${details.join(', ')})` : message;
}

async function getBaileysVersion() {
  const fallbackVersion = baileys.DEFAULT_CONNECTION_CONFIG?.version;
  let timeout;
  try {
    const result = await Promise.race([
      baileys.fetchLatestBaileysVersion(),
      new Promise((_, reject) => {
        timeout = setTimeout(
          () => reject(new Error(`Latest Baileys version fetch timed out after ${VERSION_FETCH_TIMEOUT_MS / 1000} seconds.`)),
          VERSION_FETCH_TIMEOUT_MS,
        );
      }),
    ]);

    if (
      result?.isLatest
      && Array.isArray(result.version)
      && result.version.length === 3
      && result.version.every(Number.isInteger)
    ) {
      logBridgeEvent(`Using latest WhatsApp Web protocol version ${result.version.join('.')}.`);
      return result.version;
    }

    const fetchError = result?.error?.message || 'Latest protocol version could not be fetched.';
    if (Array.isArray(fallbackVersion) && fallbackVersion.length === 3) {
      logBridgeEvent(
        `${fetchError} Falling back to Baileys bundled protocol version ${fallbackVersion.join('.')}.`,
        'warn',
      );
      return fallbackVersion;
    }
    throw new Error(fetchError);
  } catch (error) {
    if (Array.isArray(fallbackVersion) && fallbackVersion.length === 3) {
      logBridgeEvent(
        `${error.message} Falling back to Baileys bundled protocol version ${fallbackVersion.join('.')}.`,
        'warn',
      );
      return fallbackVersion;
    }
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

function scheduleReconnect() {
  if (reconnectTimer || connectionStatus === 'logged_out') {
    return;
  }

  const delay = Math.min(2000 * (2 ** reconnectAttempt), 30000);
  reconnectAttempt += 1;
  logBridgeEvent(`Retrying WhatsApp connection in ${delay / 1000} seconds.`);
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    startWhatsApp();
  }, delay);
}

async function startWhatsApp() {
  if (isConnecting || sock || connectionStatus === 'logged_out') {
    return;
  }

  const attemptId = ++activeStartAttempt;
  isConnecting = true;
  setConnectionStatus('connecting');
  logBridgeEvent(`Starting WhatsApp connection on port ${PORT}.`);
  connectionAttemptTimer = setTimeout(() => {
    if (attemptId !== activeStartAttempt || !isConnecting) {
      return;
    }

    connectionAttemptTimer = null;
    activeStartAttempt += 1;
    isConnecting = false;
    const error = `WhatsApp bridge initialization did not complete within ${CONNECTION_TIMEOUT_MS / 1000} seconds.`;
    setConnectionStatus('disconnected', error);
    logBridgeEvent(error, 'error');
  }, CONNECTION_TIMEOUT_MS);

  try {
    if (!baileys) {
      // Baileys v7 is ESM-only; this file remains compatible with the CommonJS project.
      baileys = await import('@whiskeysockets/baileys');
    }
    if (attemptId !== activeStartAttempt) {
      return;
    }

    if (!protocolVersion) {
      protocolVersion = await getBaileysVersion();
      if (attemptId !== activeStartAttempt) {
        return;
      }
    }

    const { state, saveCreds } = await baileys.useMultiFileAuthState(AUTH_DIRECTORY);
    if (attemptId !== activeStartAttempt) {
      return;
    }

    const socket = baileys.default({
      auth: state,
      logger,
      version: protocolVersion,
      browser: baileys.Browsers.windows('Chrome'),
    });
    sock = socket;
    clearConnectionAttemptTimer();

    connectionAttemptTimer = setTimeout(() => {
      if (sock !== socket || connectionStatus !== 'connecting') {
        return;
      }

      const error = `No QR code or connection response received within ${CONNECTION_TIMEOUT_MS / 1000} seconds.`;
      connectionAttemptTimer = null;
      currentQR = '';
      setConnectionStatus('disconnected', error);
      logBridgeEvent(error, 'error');
      sock = null;
      try {
        socket.end(new Error(error));
      } catch (closeError) {
        logBridgeEvent(`Could not close the timed-out WhatsApp socket: ${closeError.message}`, 'error');
      }
      scheduleReconnect();
    }, CONNECTION_TIMEOUT_MS);

    socket.ev.on('creds.update', saveCreds);
    socket.ev.on('connection.update', ({ connection, lastDisconnect, qr }) => {
      if (sock !== socket) {
        return;
      }
      updatedAt = new Date().toISOString();
      if (qr) {
        clearConnectionAttemptTimer();
        reconnectAttempt = 0;
        currentQR = qr;
        setConnectionStatus('waiting_for_scan', '');
        logBridgeEvent('WhatsApp QR code generated and ready to scan.');
      }

      if (connection === 'open') {
        clearConnectionAttemptTimer();
        reconnectAttempt = 0;
        currentQR = '';
        setConnectionStatus('connected', '');
        logBridgeEvent('WhatsApp connected.');
      } else if (connection === 'close') {
        const statusCode = lastDisconnect?.error?.output?.statusCode;
        const loggedOut = statusCode === baileys.DisconnectReason.loggedOut;
        const closeError = formatConnectionError(lastDisconnect?.error);

        if (sock === socket) {
          sock = null;
          clearConnectionAttemptTimer();
        }
        currentQR = '';
        setConnectionStatus(
          isLoggingOut ? 'disconnected' : (loggedOut ? 'logged_out' : 'disconnected'),
          isLoggingOut ? '' : (loggedOut ? 'WhatsApp session is logged out.' : closeError),
        );

        if (isLoggingOut) {
          return;
        }
        if (loggedOut) {
          logBridgeEvent('WhatsApp session logged out; a new QR code is required.', 'error');
        } else {
          logBridgeEvent(`WhatsApp connection closed: ${closeError}. Reconnecting shortly.`, 'warn');
          scheduleReconnect();
        }
      }
    });
  } catch (error) {
    if (attemptId !== activeStartAttempt) {
      return;
    }
    clearConnectionAttemptTimer();
    sock = null;
    currentQR = '';
    setConnectionStatus('disconnected', error.message || 'Failed to start WhatsApp connection.');
    logBridgeEvent(`Failed to start WhatsApp connection: ${lastError}`, 'error');
    scheduleReconnect();
  } finally {
    if (attemptId === activeStartAttempt) {
      isConnecting = false;
    }
  }
}

app.get('/status', (req, res) => {
  return res.json({
    status: connectionStatus,
    qr: currentQR,
    error: lastError,
    updatedAt,
  });
});

app.get('/health', (req, res) => {
  return res.json({
    service: 'superpos-whatsapp-bridge',
    api_version: 3,
    port: PORT,
    status: connectionStatus,
  });
});

app.post('/connect', async (req, res) => {
  if (connectionStatus === 'connected' || connectionStatus === 'waiting_for_scan') {
    return res.json({ status: connectionStatus, qr: currentQR });
  }
  if (isConnecting || sock) {
    return res.status(202).json({ status: connectionStatus, qr: '', error: lastError });
  }

  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }

  if (connectionStatus === 'logged_out') {
    try {
      await fs.rm(AUTH_DIRECTORY, { recursive: true, force: true });
    } catch (error) {
      return res.status(500).json({
        status: 'error',
        message: `Could not clear the expired WhatsApp session: ${error.message}`,
      });
    }
  }

  isLoggingOut = false;
  currentQR = '';
  reconnectAttempt = 0;
  setConnectionStatus('disconnected', '');
  startWhatsApp();
  return res.status(202).json({ status: 'connecting', qr: '' });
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
