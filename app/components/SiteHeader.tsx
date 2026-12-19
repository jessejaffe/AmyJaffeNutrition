type SiteHeaderProps = {
  pathPrefix: string;
  page?: "services" | "testimonials" | "intro";
};

const socialLinks = [
  { name: "Instagram", href: "https://www.instagram.com/stickynotesnutritiontherapist/", icon: "images/social-instagram.svg" },
  { name: "Facebook", href: "https://www.facebook.com/nutritionstickynotesAmyJaffe", icon: "images/social-facebook.svg" },
  { name: "LinkedIn", href: "https://www.linkedin.com/in/amysjaffe/", icon: "images/social-linkedin.svg" },
];

export function GoogleWord() {
  return (
    <span className="google-word" aria-hidden="true">
      <span className="google-blue">G</span><span className="google-red">o</span><span className="google-yellow">o</span><span className="google-blue">g</span><span className="google-green">l</span><span className="google-red">e</span>
    </span>
  );
}

export default function SiteHeader({ pathPrefix, page }: SiteHeaderProps) {
  const testimonials = page === "testimonials" ? "./" : `${pathPrefix}testimonials/`;
  const contact = page === "intro" ? "#request" : `${pathPrefix}#contact`;
  const links = (
    <>
      <a href={`${pathPrefix}#about`}>About</a>
      <a href={`${pathPrefix}#services`} aria-current={page === "services" ? "page" : undefined}>Services</a>
      <a href={testimonials} aria-current={page === "testimonials" ? "page" : undefined}>Testimonials</a>
    </>
  );
  const socials = socialLinks.map((social) => (
    <a href={social.href} target="_blank" rel="noreferrer" aria-label={social.name} key={social.name}>
      <img src={`${pathPrefix}${social.icon}`} alt="" />
    </a>
  ));

  return (
    <header className="site-header">
      <a className="brand" href={`${pathPrefix}#home`} aria-label="Amy Jaffe Nutrition home">
        <span className="brand-mark" aria-hidden="true"><i /><i /><i /><i /><i /></span>
        <span><strong>Amy Jaffe</strong><small>Nutrition</small></span>
      </a>
      <nav className="desktop-nav" aria-label="Primary navigation">{links}</nav>
      <a className="header-reviews" href={`${testimonials}#google-reviews`} aria-label="Read Google Reviews, 5 out of 5 stars">
        <span className="header-reviews-title"><GoogleWord /> Reviews</span>
        <span className="header-reviews-rating" aria-hidden="true">
          <strong>5.0</strong>
          {[0, 1, 2, 3, 4].map((star) => (
            <svg key={star} viewBox="0 0 24 24" width="18" height="18" fill="currentColor">
              <path d="M12 1 15.4 8.2 23.3 9.2 17.5 14.7 19 22.6 12 18.7 5 22.6 6.5 14.7 .7 9.2 8.6 8.2Z" />
            </svg>
          ))}
        </span>
      </a>
      <div className="header-social-links" aria-label="Social media">{socials}</div>
      <a className="header-cta" href={contact}>
        {page === "intro" ? "Request a call" : "Let's talk"} <span aria-hidden="true">↗</span>
      </a>
      <details className="mobile-menu">
        <summary aria-label="Open navigation"><span /><span /></summary>
        <nav aria-label="Mobile navigation">
          {links}
          <a href={contact}>{page === "intro" ? "Request a call" : "Contact"}</a>
          <div className="mobile-social-links" aria-label="Social media">{socials}</div>
        </nav>
      </details>
    </header>
  );
}
