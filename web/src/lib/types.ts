/** Форми даних, які віддає API Django (server/api/serializers.py). */

export type CompanyBrief = { id: number; title: string; code: string };

export type Company = CompanyBrief & {
  legal_form: string;
  name: string;
  is_vat_payer: boolean;
  vat_number: string;
  legal_address: string;
  phone: string;
  email: string;
  iban: string;
  bank_name: string;
  is_customer: boolean;
  is_carrier: boolean;
  is_shipper: boolean;
  is_consignee: boolean;
  roles: string[];
  accreditation: number;
  accreditation_display: string;
};

export type Membership = {
  company: Company;
  position: string;
  position_display: string;
  is_admin: boolean;
};

export type Me = {
  id: number;
  email: string;
  first_name: string;
  last_name: string;
  memberships: Membership[];
};

export type DemoUser = {
  email: string;
  name: string;
  position: string;
  company: string;
  roles: string[];
};
