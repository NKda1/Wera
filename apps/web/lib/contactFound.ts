// 6 Dec: the contact details read off an uploaded CV (`CvProposal.contact`), offered beside it.
// The agent reads them in code before the text is scrubbed, and they are saved only when the person
// keeps them ("Use these contact details"), through the same PUT /cv/contact as the editor's fields.
import type { Contact, ContactProposal } from "./types";

/** "name@example.com · +44 7700 900123 · London, UK", or "" when nothing was found. */
export function foundLine(found: ContactProposal | null | undefined): string {
  return [found?.email, found?.phone, found?.location].filter((x): x is string => Boolean(x?.trim())).join(" · ");
}

/** The stored contact with what the CV gave in place of it. A detail the CV doesn't give keeps the
 *  stored one: an upload with no phone number never wipes the phone. The CV's place is the address. */
export function withFound(contact: Contact, found: ContactProposal | null | undefined): Contact {
  if (!found) return contact;
  return {
    ...contact,
    email: found.email?.trim() || contact.email,
    phone: found.phone?.trim() || contact.phone,
    address: found.location?.trim() || contact.address,
  };
}
