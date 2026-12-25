import { useCallback, useEffect, useState } from "react";
import { Button, Text, View } from "react-native";
import { api, signedIn, SignedOut, signOut, useSignIn } from "../auth";

interface Me { email: string | null; organizations: { id: string; name: string; role: string }[] }

export default function Home() {
  const signIn = useSignIn();
  const [session, setSession] = useState<boolean | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    api<Me>("/me").then(setMe, (e: Error) => {
      // Only a refused session signs out: being offline must not.
      if (e instanceof SignedOut) setSession(false);
      else setError(e.message);
    });
  }, []);

  useEffect(() => { signedIn().then(setSession); }, []);
  useEffect(() => { if (session) load(); }, [session, load]);

  if (session === null) return null;
  if (!session) return <View style={{ padding: 24 }}><Button title="Sign in" onPress={async () => setSession(await signIn())} /></View>;
  return (
    <View style={{ padding: 24 }}>
      {error ? (
        <>
          <Text>Could not load your account: {error}</Text>
          <Button title="Try again" onPress={load} />
        </>
      ) : (
        <Text>{me ? `Signed in as ${me.email}` : "Loading…"}</Text>
      )}
      {me?.organizations.map((o) => <Text key={o.id}>{o.name} ({o.role})</Text>)}
      <Button title="Sign out" onPress={async () => { await signOut(); setSession(false); setMe(null); }} />
    </View>
  );
}
