/**
 * WhatsApp Headless Bridge for SuperPOS
 * Lightweight Node.js/Baileys microservice running on http://127.0.0.1:3000
 * 
 * Endpoints:
 *   GET /qr          - Returns QR code image/data for pairing
 *   GET /status      - Returns connection state (CONNECTED / DISCONNECTED)
 *   POST /send       - Accepts { phone: "923XXXXXXXXX", message: "..." }
 * 
 * Installation:
 *   npm install express cors baileys qrcode body-parser
 * 
 * Usage:
 *   node whatsapp_bridge.js
 */

const express = require('express');
const cors = require('cors');
const bodyParser = require('body-parser');
const { Boom } = require('@hapi/boom');
const path = require('path');
const fs = require('fs');
const QRCode = require('qrcode');
const {
    default: makeWASocket,
    useMultiFileAuthState,
    DisconnectReason,
    isJidBroadcast,
} = require('baileys');

// ==================== CONFIGURATION ====================
const PORT = process.env.PORT || 3000;
const HOST = '127.0.0.1';
const AUTH_DIR = path.join(process.env.APPDATA || process.env.HOME, 'SuperPOS_WhatsApp_Auth');
const LOG_FILE = path.join(process.env.APPDATA || process.env.HOME, 'SuperPOS_WhatsApp_Bridge.log');

// Global connection state
let sock = null;
let isConnected = false;
let lastQRCode = null;
let connectionAttempts = 0;
const MAX_CONNECTION_ATTEMPTS = 5;

// ==================== UTILITIES ====================

/**
 * Logs messages to console and file
 */
function log(message, level = 'INFO') {
    const timestamp = new Date().toISOString();
    const logMessage = `[${timestamp}] [${level}] ${message}`;
    
    try {
        if (!fs.existsSync(path.dirname(LOG_FILE))) {
            fs.mkdirSync(path.dirname(LOG_FILE), { recursive: true });
        }
        fs.appendFileSync(LOG_FILE, logMessage + '\n', 'utf-8');
    } catch (e) {
        // Silent fail for logging errors
    }
    
    console.log(logMessage);
}

/**
 * Validates Pakistani phone number format
 */
function validatePhoneNumber(phone) {
    const digits = String(phone).replace(/\D/g, '').replace(/^0+/, '');
    
    if (digits.length < 10) return null;
    if (digits.startsWith('92')) {
        return digits.length >= 12 && digits[2] === '3' ? digits : null;
    }
    if (digits.startsWith('3') && (digits.length === 10 || digits.length === 11)) {
        return `92${digits}`;
    }
    return null;
}

/**
 * Formats phone number for WhatsApp (jid format)
 */
function formatJid(phone) {
    const validated = validatePhoneNumber(phone);
    return validated ? `${validated}@s.whatsapp.net` : null;
}

// ==================== WHATSAPP CONNECTION ====================

/**
 * Initialize WhatsApp socket connection
 */
async function connectWhatsApp() {
    try {
        if (!fs.existsSync(AUTH_DIR)) {
            fs.mkdirSync(AUTH_DIR, { recursive: true });
        }

        const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);

        sock = makeWASocket({
            auth: state,
            printQRInTerminal: true,
            browser: ['SuperPOS Bridge', 'Chrome', '120.0.0.0'],
            qrTimeout: undefined, // No timeout on QR
            shouldIgnoreJid: (jid) => isJidBroadcast(jid),
            syncFullHistory: false,
            markOnlineOnConnect: true,
            defaultQueryTimeoutMs: 0,
            // No browser launching - headless only
            headless: true,
        });

        // QR Code event
        sock.ev.on('connection.update', async (update) => {
            const { connection, lastDisconnect, qr } = update;

            // Capture QR for /qr endpoint
            if (qr) {
                try {
                    lastQRCode = await QRCode.toDataURL(qr);
                    log('QR code updated for pairing');
                } catch (err) {
                    log(`QR code generation error: ${err.message}`, 'ERROR');
                }
            }

            // Connection status
            if (connection === 'open') {
                connectionAttempts = 0;
                isConnected = true;
                log('WhatsApp connected successfully');
            } else if (connection === 'close') {
                isConnected = false;
                const shouldReconnect =
                    lastDisconnect?.error?.output?.statusCode !== DisconnectReason.loggedOut;

                if (shouldReconnect && connectionAttempts < MAX_CONNECTION_ATTEMPTS) {
                    connectionAttempts++;
                    log(`Reconnection attempt ${connectionAttempts}/${MAX_CONNECTION_ATTEMPTS}`);
                    setTimeout(() => connectWhatsApp(), 1000 * (connectionAttempts + 1));
                } else {
                    log(
                        `WhatsApp disconnected${
                            lastDisconnect?.error?.output?.statusCode === DisconnectReason.loggedOut
                                ? ' (logged out)'
                                : ''
                        }`,
                        'WARNING'
                    );
                }
            }
        });

        // Creds updated
        sock.ev.on('creds.update', saveCreds);

        log('WhatsApp connection initialized (headless mode)');
    } catch (err) {
        log(`WhatsApp connection failed: ${err.message}`, 'ERROR');
        setTimeout(connectWhatsApp, 5000);
    }
}

// ==================== EXPRESS ROUTES ====================

const app = express();
app.use(cors());
app.use(bodyParser.json());
app.use(bodyParser.urlencoded({ extended: true }));

/**
 * GET /qr - Returns QR code for pairing
 */
app.get('/qr', (req, res) => {
    if (!lastQRCode) {
        return res.status(503).json({
            status: 'error',
            message: 'QR code not available. Bridge may be reconnecting or already connected.',
        });
    }

    // Return as data URL or image
    if (req.query.format === 'image') {
        res.set('Content-Type', 'image/png');
        const base64 = lastQRCode.replace('data:image/png;base64,', '');
        res.send(Buffer.from(base64, 'base64'));
    } else {
        res.json({
            status: 'success',
            qr: lastQRCode,
            message: 'Scan with WhatsApp to link this device.',
        });
    }
});

/**
 * GET /status - Returns connection state
 */
app.get('/status', (req, res) => {
    res.json({
        status: isConnected ? 'CONNECTED' : 'DISCONNECTED',
        connected: isConnected,
        lastQRAvailable: lastQRCode !== null,
    });
});

/**
 * POST /send - Send WhatsApp message
 * Body: { phone: "923XXXXXXXXX", message: "..." }
 */
app.post('/send', async (req, res) => {
    try {
        const { phone, message } = req.body;

        // Validation
        if (!phone || !message) {
            return res.status(400).json({
                status: 'error',
                message: 'Missing phone or message field',
            });
        }

        const jid = formatJid(phone);
        if (!jid) {
            return res.status(400).json({
                status: 'error',
                message: `Invalid phone number format: ${phone}`,
            });
        }

        // Check connection
        if (!isConnected || !sock) {
            return res.status(503).json({
                status: 'error',
                message: 'WhatsApp bridge is not connected. Try linking device via /qr endpoint.',
            });
        }

        // Send message
        try {
            const result = await sock.sendMessage(jid, { text: String(message).trim() });
            log(`Message sent to ${phone}: ${message.substring(0, 50)}...`);
            res.json({
                status: 'success',
                message: `Message sent to ${phone}`,
                messageKey: result.key.id,
            });
        } catch (sendErr) {
            if (sendErr.message.includes('not a member')) {
                log(`Send failed for ${phone}: User not in contact list`, 'WARNING');
                return res.status(400).json({
                    status: 'error',
                    message: 'User is not a valid WhatsApp contact or has privacy settings blocking messages',
                });
            }
            throw sendErr;
        }
    } catch (err) {
        log(`POST /send error: ${err.message}`, 'ERROR');
        res.status(500).json({
            status: 'error',
            message: err.message,
        });
    }
});

/**
 * GET /health - Health check
 */
app.get('/health', (req, res) => {
    res.json({
        status: 'ok',
        service: 'WhatsApp Bridge',
        connected: isConnected,
    });
});

/**
 * GET / - Info endpoint
 */
app.get('/', (req, res) => {
    res.json({
        service: 'SuperPOS WhatsApp Bridge',
        version: '1.0.0',
        endpoints: {
            GET: {
                '/health': 'Service health check',
                '/status': 'Get WhatsApp connection status',
                '/qr': 'Get QR code for device pairing',
            },
            POST: {
                '/send': 'Send WhatsApp message (body: {phone, message})',
            },
        },
    });
});

/**
 * 404 handler
 */
app.use((req, res) => {
    res.status(404).json({
        status: 'error',
        message: 'Endpoint not found',
    });
});

/**
 * Error handler
 */
app.use((err, req, res, next) => {
    log(`Express error: ${err.message}`, 'ERROR');
    res.status(500).json({
        status: 'error',
        message: err.message,
    });
});

// ==================== SERVER STARTUP ====================

const server = app.listen(PORT, HOST, async () => {
    log(`WhatsApp Bridge listening on http://${HOST}:${PORT}`);
    log('Endpoints: GET /health, /status, /qr - POST /send');
    
    // Start WhatsApp connection
    await connectWhatsApp();
});

// Graceful shutdown
process.on('SIGINT', async () => {
    log('Shutting down WhatsApp Bridge...');
    if (sock) {
        await sock.end();
    }
    server.close(() => {
        log('Server closed');
        process.exit(0);
    });
});

process.on('unhandledRejection', (reason, promise) => {
    log(`Unhandled rejection: ${reason}`, 'ERROR');
});

process.on('uncaughtException', (error) => {
    log(`Uncaught exception: ${error.message}`, 'ERROR');
});
