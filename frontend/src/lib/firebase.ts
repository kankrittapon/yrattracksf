import {type FirebaseApp, getApps, initializeApp} from "firebase/app";
import {getAuth, type Auth} from "firebase/auth";
import {getDatabase, type Database} from "firebase/database";

// Public Web SDK config - this is application configuration, not a secret
// (see README.md "Environment Variables": PUBLIC vs SECRET). Never put the
// Admin SDK service-account credentials here or anywhere in frontend/.
const firebaseConfig = {
  apiKey: process.env.NEXT_PUBLIC_FIREBASE_API_KEY,
  authDomain: process.env.NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN,
  projectId: process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID,
  storageBucket: process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET,
  messagingSenderId: process.env.NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID,
  appId: process.env.NEXT_PUBLIC_FIREBASE_APP_ID,
  databaseURL: process.env.NEXT_PUBLIC_FIREBASE_DATABASE_URL,
};

// No Analytics - unrelated to live race functionality (see refactor brief
// PHASE 3), and would need its own consent handling this project doesn't
// have yet.

let app: FirebaseApp | null = null;

export function getFirebaseApp(): FirebaseApp {
  if (!app) {
    app = getApps()[0] ?? initializeApp(firebaseConfig);
  }
  return app;
}

let authInstance: Auth | null = null;
export function getFirebaseAuth(): Auth {
  if (!authInstance) authInstance = getAuth(getFirebaseApp());
  return authInstance;
}

let dbInstance: Database | null = null;
export function getFirebaseDatabase(): Database {
  if (!dbInstance) dbInstance = getDatabase(getFirebaseApp());
  return dbInstance;
}
